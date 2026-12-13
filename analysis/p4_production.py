"""Extract auditable statistical and operational evidence from P4 production runs."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import platform
import resource
import shutil
import subprocess
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from statistics import mean, median, stdev
from time import perf_counter
from typing import Any

import matplotlib

matplotlib.use("Agg")
import pyarrow as pa
import pyarrow.parquet as pq
from matplotlib import pyplot as plt
from shapely import from_wkb, unary_union
from shapely.geometry import LineString, Point

from autonomy_at_scale.centralized import Configuration
from autonomy_at_scale.centralized_scenario import FLOWS, RATE_HIGH, RATE_LOW, OperatingCondition
from autonomy_at_scale.experiment import RunSpec, identity
from autonomy_at_scale.facility import build_facility
from autonomy_at_scale.parking import initial_parking
from autonomy_at_scale.pedestrian_trips import DEFAULT_TIMETABLE, Regime
from autonomy_at_scale.production_economics import Economics, ErlangService, TransportEstimate
from autonomy_at_scale.random_streams import make_rng
from autonomy_at_scale.route_catalogue import RouteCatalogue
from autonomy_at_scale.visual_replay import load_run
from autonomy_at_scale.workload import offered_workload

# Keep the standalone script entry point used by the campaign reproduction command.
if __package__:
    from .experiment1 import pairing, reconstruct
else:
    from experiment1 import pairing, reconstruct

ROOT = Path(__file__).resolve().parents[1]
HORIZON = 28_800
GRID_SECONDS = 60
ARCHITECTURES = ("centralized", "decentralized")
COMPONENTS = ("holding", "lateness", "motion")
METRIC_TOLERANCE = 1e-6
SOURCE_REVISION = "154f4f2fe35b9b9178f0a8e6f08e43f36ed57ff4"
SOURCE_SHA256 = "9ba924a8924f878ab14e852181d7fc56de8c1c8aa15a6daa0f50e69f61b897fa"
CATALOGUE_SHA256 = "0e81207679e6d8956924f1d7a8cb60e02a235471f5300b97c9d8afb35dee4bc8"
DEPENDENCY_SHA256 = "e90809df0af31bd8fc368f198364b4f7b2d0135d6582b1b32dcad24378c1a5d8"
IMAGE_SHA256 = "753cf80ef90a4c8b30c5ea0b224d9861810ecb6459e3690e8c0b8c298695c64f"
MANIFEST_SHA256 = {
    "campaign.json": "2d6d1ef16dbf524dd379a0cfd554b37577c9374c6b5c8c9a92d65fd537ca531a",
    "experiment-1.json": "e77a8162498168b3f9512f475060e796ba9723db2048e19e2cdfd99b022363d5",
    "experiment-2.json": "e2f5ac924435084d1cbb8d1ea1db90384d1f3e7f526966a94e597d516ab63ed8",
    "wave-1.json": "69493a7e331a80c37c4337c4dab2ac8ecbe40ece727411a518580a0f2e0ffb1f",
    "wave-2.json": "1da8edab4e286567e415f63da8b13255f34c115df2f56698b97dc5048d2a4d23",
    "wave-3.json": "3bd016c99bf72306319d92642c7c1fc5e7e6eb3055d738d6e733a44dec12e2e4",
    "smoke.json": "c19cdc440ff2cb9d4557511e967b7456b770dd051af6e336f8d4a4baeb07980b",
}
COLORS = {"centralized": "#14656b", "decentralized": "#9d492f"}


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def summarize(values: Sequence[float]) -> dict[str, float | int | None]:
    if not values:
        return {
            "n": 0,
            "mean": None,
            "sd": None,
            "se": None,
            "median": None,
            "minimum": None,
            "maximum": None,
            "positive": 0,
            "negative": 0,
            "zero": 0,
        }
    sd = stdev(values) if len(values) > 1 else None
    return {
        "n": len(values),
        "mean": mean(values),
        "sd": sd,
        "se": sd / math.sqrt(len(values)) if sd is not None else None,
        "median": median(values),
        "minimum": min(values),
        "maximum": max(values),
        "positive": sum(value > 0 for value in values),
        "negative": sum(value < 0 for value in values),
        "zero": sum(value == 0 for value in values),
    }


def integrate_events(events: list[tuple[float, int]], horizon: float) -> tuple[int, float]:
    """Return terminal count and exact count-time area on [0, horizon]."""
    count = 0
    area = 0.0
    previous = 0.0
    for epoch, delta in sorted(events):
        if epoch > horizon:
            break
        area += count * (epoch - previous)
        count += delta
        previous = epoch
    return count, area + count * (horizon - previous)


def conservation(initial: int, arrivals: int, completions: int) -> int:
    return initial + arrivals - completions


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n")


def _write_json_atomic(path: Path, payload: Any) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    _write_json(temporary, payload)
    temporary.replace(path)


def _write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str] | None = None) -> None:
    if fields is None:
        fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="raise")
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    key: json.dumps(value, sort_keys=True, allow_nan=False)
                    if isinstance(value, (dict, list, tuple))
                    else value
                    for key, value in row.items()
                }
            )


def _write_parquet(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        raise ValueError(f"refusing to write an empty evidence table: {path.name}")
    pq.write_table(pa.Table.from_pylist(rows), path, compression="zstd")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text())


def _spec_key(spec: RunSpec) -> str:
    return canonical(asdict(spec))


def build_batch(campaign_root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Join immutable manifests to their actual retrieved completed telemetry."""
    manifest_paths = {name: campaign_root / name for name in MANIFEST_SHA256}
    checksums = {name: _sha256(path) for name, path in manifest_paths.items()}
    if checksums != MANIFEST_SHA256:
        raise ValueError(f"campaign manifest checksum mismatch: {checksums}")
    catalogue = ROOT / "outputs/p3.2-catalogue.npz"
    if _sha256(catalogue) != CATALOGUE_SHA256:
        raise ValueError("route catalogue checksum does not match the submitted campaign")
    if _sha256(ROOT / "uv.lock") != DEPENDENCY_SHA256:
        raise ValueError("dependency lock checksum does not match the submitted campaign")

    experiment_specs: dict[str, str] = {}
    wave_specs: dict[str, int] = {}
    parsed_manifests: dict[str, list[RunSpec]] = {}
    for name in ("campaign.json", "experiment-1.json", "experiment-2.json", "wave-1.json", "wave-2.json", "wave-3.json"):
        parsed_manifests[name] = [
            RunSpec.from_dict(row) for row in _read_json(manifest_paths[name])
        ]
    for name, experiment in (("experiment-1.json", "experiment1"), ("experiment-2.json", "experiment2")):
        for spec in parsed_manifests[name]:
            key = _spec_key(spec)
            if key in experiment_specs:
                raise ValueError("duplicate specification across experiment manifests")
            experiment_specs[key] = experiment
    if len(experiment_specs) != 336:
        raise ValueError("experiment manifests do not specify exactly 336 unique runs")
    if len(parsed_manifests["campaign.json"]) != 336:
        raise ValueError("campaign manifest does not contain 336 runs")
    if { _spec_key(spec) for spec in parsed_manifests["campaign.json"] } != set(experiment_specs):
        raise ValueError("campaign and experiment manifests differ")
    for wave, name in enumerate(("wave-1.json", "wave-2.json", "wave-3.json"), start=1):
        for spec in parsed_manifests[name]:
            key = _spec_key(spec)
            if key in wave_specs or key not in experiment_specs:
                raise ValueError("wave manifests duplicate or add an unknown run")
            wave_specs[key] = wave
    if set(wave_specs) != set(experiment_specs):
        raise ValueError("wave manifests do not partition the campaign")
    if [len(parsed_manifests[f"wave-{wave}.json"]) for wave in (1, 2, 3)] != [112] * 3:
        raise ValueError("wave manifests have unexpected run counts")
    if len(parsed_manifests["experiment-1.json"]) != 192 or len(parsed_manifests["experiment-2.json"]) != 144:
        raise ValueError("experiment manifest counts are incorrect")

    expected: dict[int, set[str]] = {1: set(), 2: set(), 3: set()}
    for key, wave in wave_specs.items():
        expected[wave].add(key)
    records: list[dict[str, Any]] = []
    seen_run_ids: set[str] = set()
    seen_specs: set[str] = set()
    for wave in (1, 2, 3):
        root = campaign_root / "scc-results" / f"output-wave{wave}"
        run_dirs = sorted(path for path in root.iterdir() if path.is_dir() and path.name != "logs")
        found_specs: set[str] = set()
        for run_dir in run_dirs:
            status_path = run_dir / "status.json"
            if not status_path.is_file():
                raise ValueError(f"run directory lacks status.json: {run_dir}")
            status = _read_json(status_path)
            spec = RunSpec.from_dict(status["spec"])
            key = _spec_key(spec)
            if key not in expected[wave] or key in found_specs:
                raise ValueError(f"unexpected or duplicate run specification: {run_dir.name}")
            found_specs.add(key)
            if status["status"] != "complete":
                raise ValueError(f"scientific run is not complete: {run_dir.name}")
            if status["run_id"] in seen_run_ids or status["run_id"] != run_dir.name:
                raise ValueError(f"duplicate or mismatched run identity: {run_dir.name}")
            if key in seen_specs:
                raise ValueError(f"duplicate scientific realization: {run_dir.name}")
            seen_run_ids.add(status["run_id"])
            seen_specs.add(key)
            if status["scenario_seed"] != spec.seed:
                raise ValueError(f"scenario seed differs from RunSpec: {run_dir.name}")
            if status["run_id"] != identity(spec, status["provenance"]):
                raise ValueError(f"run identity hash mismatch: {run_dir.name}")
            if status["provenance"].get("source_sha256") != SOURCE_SHA256:
                raise ValueError(f"source provenance mismatch: {run_dir.name}")
            if status["provenance"].get("catalogue_sha256") != CATALOGUE_SHA256:
                raise ValueError(f"catalogue provenance mismatch: {run_dir.name}")
            attempts = sorted(run_dir.glob("attempt-*"))
            if len(attempts) != 1 or attempts[0].name != f"attempt-{status['attempt']:04d}":
                raise ValueError(f"unexpected production attempt inventory: {run_dir.name}")
            telemetry = attempts[0] / "telemetry"
            marker = _read_json(telemetry / "COMPLETE.json")
            metadata = _read_json(telemetry / "metadata.json")
            summary_path = telemetry / "central-summary.json"
            summary = _read_json(summary_path)
            result = status["result"]
            expected_configuration = {
                **asdict(spec.condition),
            }
            effective = result["configuration"]
            if (
                effective["architecture"] != spec.architecture
                or effective["horizon"] != spec.horizon
                or effective["seed"] != spec.seed
                or effective["condition"] != expected_configuration
                or result["time"] != spec.horizon
                or marker["actual_end_time"] != spec.horizon
                or metadata["run_id"] != status["run_id"]
                or canonical(metadata["configuration"]) != canonical(effective)
                or canonical(summary) != canonical(result)
            ):
                raise ValueError(f"effective configuration or horizon mismatch: {run_dir.name}")
            replay, _ = load_run(telemetry)
            del replay
            relative = telemetry.relative_to(ROOT).as_posix()
            records.append(
                {
                    **status,
                    "experiment": experiment_specs[key],
                    "wave": wave,
                    "output": relative,
                }
            )
        if found_specs != expected[wave]:
            raise ValueError(f"wave {wave} is missing one or more manifest runs")
    if len(records) != 336 or len(seen_specs) != 336:
        raise ValueError("retrieved campaign does not contain exactly 336 unique runs")

    replications = sorted({row["spec"]["replication"] for row in records})
    if len(replications) != 12:
        raise ValueError("campaign does not contain 12 distinct replication identities")
    seeds_by_replication: dict[int, set[int]] = defaultdict(set)
    cells: Counter[tuple[Any, ...]] = Counter()
    block_counts: Counter[int] = Counter()
    architecture_counts: Counter[tuple[int, str]] = Counter()
    for record in records:
        spec = record["spec"]
        seeds_by_replication[spec["replication"]].add(record["scenario_seed"])
        block_counts[spec["replication"]] += 1
        architecture_counts[(spec["replication"], spec["architecture"])] += 1
        condition = spec["condition"]
        cell = (
            record["experiment"],
            spec["architecture"],
            spec["replication"],
            canonical(condition),
        )
        cells[cell] += 1
    if any(len(values) != 1 for values in seeds_by_replication.values()):
        raise ValueError("a replication does not share one derived scenario seed")
    if set(block_counts.values()) != {28} or set(architecture_counts.values()) != {14}:
        raise ValueError("replication blocks must contain 28 runs and 14 per architecture")
    if len({next(iter(value)) for value in seeds_by_replication.values()}) != 12:
        raise ValueError("scenario seeds are not unique across replications")
    if any(count != 1 for count in cells.values()):
        raise ValueError("a treatment cell contains duplicate realizations")
    experiment1_specs = parsed_manifests["experiment-1.json"]
    experiment2_specs = parsed_manifests["experiment-2.json"]
    required_replications = set(range(100, 112))
    if any(
        spec.root_seed != 570
        or spec.replication not in required_replications
        or spec.horizon != HORIZON
        or spec.condition.initial_state != "balanced-wip-v1"
        for spec in parsed_manifests["campaign.json"]
    ):
        raise ValueError("campaign seed, replication identity, horizon, or initial state differs")
    expected_experiment1 = {
        (
            architecture,
            replication,
            alpha,
            pedestrian,
        )
        for architecture in ARCHITECTURES
        for replication in required_replications
        for alpha in (0.5, 1.0, 1.5, 2.0)
        for pedestrian in ("nominal", "no-trips")
    }
    actual_experiment1 = {
        (
            spec.architecture,
            spec.replication,
            spec.condition.arrival_multiplier,
            spec.condition.pedestrian,
        )
        for spec in experiment1_specs
    }
    if actual_experiment1 != expected_experiment1 or any(
        spec.condition.operation_mean_multiplier != 1.0
        or spec.condition.rush_fraction != 0.0
        or spec.condition.rush_compression != 1.0
        for spec in experiment1_specs
    ):
        raise ValueError("Experiment 1 treatment grid differs from the commissioned design")
    expected_experiment2 = {
        (
            architecture,
            replication,
            multiplier,
            rush_fraction,
            rush_compression,
        )
        for architecture in ARCHITECTURES
        for replication in required_replications
        for multiplier in (26.785714285714285, 53.57142857142857, 75.89285714285714)
        for rush_fraction, rush_compression in ((0.0, 1.0), (0.1, 0.5))
    }
    actual_experiment2 = {
        (
            spec.architecture,
            spec.replication,
            spec.condition.operation_mean_multiplier,
            spec.condition.rush_fraction,
            spec.condition.rush_compression,
        )
        for spec in experiment2_specs
    }
    if actual_experiment2 != expected_experiment2 or any(
        spec.condition.arrival_multiplier != 1.0
        or spec.condition.pedestrian != "nominal"
        for spec in experiment2_specs
    ):
        raise ValueError("Experiment 2 treatment grid differs from the commissioned design")
    required_wave_replications = {
        1: set(range(100, 104)),
        2: set(range(104, 108)),
        3: set(range(108, 112)),
    }
    for wave, keys in expected.items():
        wave_replications = {
            spec.replication
            for spec in parsed_manifests[f"wave-{wave}.json"]
        }
        if wave_replications != required_wave_replications[wave]:
            raise ValueError(f"wave {wave} contains unexpected replication blocks")

    smoke = _read_json(manifest_paths["smoke.json"])
    batch = {
        "schema_version": 1,
        "campaign": "ME570 P4 production",
        "source_revision": SOURCE_REVISION,
        "source_sha256": SOURCE_SHA256,
        "catalogue_sha256": CATALOGUE_SHA256,
        "dependency_lock_sha256": DEPENDENCY_SHA256,
        "manifest_sha256": checksums,
        "excluded_smoke_specs": smoke,
        "runs": sorted(
            records,
            key=lambda row: (
                row["experiment"],
                row["spec"]["replication"],
                row["spec"]["architecture"],
                canonical(row["spec"]["condition"]),
            ),
        ),
    }
    provenance = {
        "campaign_source_revision": SOURCE_REVISION,
        "campaign_source_sha256": SOURCE_SHA256,
        "catalogue_path": "outputs/p3.2-catalogue.npz",
        "catalogue_sha256": CATALOGUE_SHA256,
        "dependency_lock_path": "uv.lock",
        "dependency_lock_sha256": DEPENDENCY_SHA256,
        "submitted_singularity_image_sha256": IMAGE_SHA256,
        "campaign_manifest_sha256": checksums,
        "campaign_record_path": "outputs/p4-production/campaign-record.md",
        "campaign_record_sha256": _sha256(campaign_root / "campaign-record.md"),
        "artifact_audit_sha256": _sha256(campaign_root / "artifact-audit.md"),
        "integrity_note": (
            "The pinned campaign source inventory is the submitted 35-module inventory. "
            "The current checkout is newer; campaign provenance is taken from each run and "
            "the immutable campaign record, not from a current source-tree glob."
        ),
    }
    return batch, provenance


def _bins_for_intervals(
    intervals: list[tuple[float, float]], horizon: float, step: int
) -> list[float]:
    bins = [0.0] * (int(horizon // step) + 1)
    for start, end in intervals:
        _add_interval_to_bins(bins, start, end, horizon, step)
    return bins


def _add_interval_to_bins(
    bins: list[float], start: float, end: float, horizon: float, step: int
) -> None:
    cursor = max(0.0, start)
    end = min(horizon, end)
    while cursor < end:
        index = min(int(cursor // step) + 1, len(bins) - 1)
        stop = min(end, index * step)
        bins[index] += stop - cursor
        cursor = stop


def _cumulative(values: list[float]) -> list[float]:
    total = 0.0
    result = []
    for value in values:
        total += value
        result.append(total)
    return result


def _pedestrian_wait_intervals(
    execution: list[dict[str, Any]], horizon: float
) -> tuple[list[tuple[float, float]], list[dict[str, Any]]]:
    opened: dict[tuple[int, int], float] = {}
    intervals: list[tuple[float, float]] = []
    episodes: list[dict[str, Any]] = []
    for row in sorted(execution, key=lambda item: item["time"]):
        if row["robot"] is None or row["commitment"] is None:
            continue
        key = (row["robot"], row["commitment"])
        if row["outcome"] == "stopped" and row["reason"] == "pedestrian":
            if key in opened:
                raise ValueError(f"duplicate pedestrian stop transition: {key}")
            opened[key] = row["time"]
        elif row["outcome"] == "resumed" and row["reason"] == "pedestrian":
            if key not in opened:
                raise ValueError(f"pedestrian resume lacks a matching stop: {key}")
            start = opened.pop(key)
            intervals.append((start, row["time"]))
            episodes.append(
                {
                    "episode_type": "pedestrian_wait",
                    "robot": key[0],
                    "commitment": key[1],
                    "start": start,
                    "end": row["time"],
                    "duration_s": row["time"] - start,
                    "horizon_censored": False,
                    "source": "execution.parquet stopped/resumed events",
                }
            )
    for key, start in sorted(opened.items()):
        intervals.append((start, horizon))
        episodes.append(
            {
                "episode_type": "pedestrian_wait",
                "robot": key[0],
                "commitment": key[1],
                "start": start,
                "end": horizon,
                "duration_s": horizon - start,
                "horizon_censored": True,
                "source": "execution.parquet stopped event, censored at horizon",
            }
        )
    return intervals, episodes


def _resource_block_intervals(
    execution: list[dict[str, Any]], horizon: float
) -> tuple[dict[int, float], list[dict[str, Any]]]:
    opened: dict[int, tuple[float, str | None]] = {}
    per_robot: dict[int, float] = defaultdict(float)
    episodes: list[dict[str, Any]] = []

    def close(robot: int, end: float, censored: bool = False) -> None:
        current = opened.pop(robot, None)
        if current is None:
            return
        start, edge = current
        duration = max(0.0, end - start)
        per_robot[robot] += duration
        episodes.append(
            {
                "episode_type": "resource_blocked",
                "robot": robot,
                "edge": edge,
                "start": start,
                "end": end,
                "duration_s": duration,
                "horizon_censored": censored,
                "source": "reconstructed from execution.parquet arbitration transitions",
            }
        )

    for row in sorted(execution, key=lambda item: item["time"]):
        robot = row["robot"]
        if robot is None:
            continue
        outcome = row["outcome"]
        if outcome == "denied":
            if row["reason"] == "clearance_required":
                close(robot, row["time"])
                continue
            current = opened.get(robot)
            if current is not None and current[1] != row["edge"]:
                close(robot, row["time"])
            if robot not in opened:
                opened[robot] = (row["time"], row["edge"])
        elif outcome == "admitted":
            close(robot, row["time"])
        elif outcome == "blocked_at_horizon":
            close(robot, horizon, censored=True)
    for robot in list(opened):
        close(robot, horizon, censored=True)
    return dict(per_robot), episodes


def _line_parts(geometry: Any) -> list[Any]:
    if geometry.is_empty:
        return []
    if geometry.geom_type == "LineString":
        return [geometry]
    if hasattr(geometry, "geoms"):
        return [part for child in geometry.geoms for part in _line_parts(child)]
    return []


def _crossing_exposure_bins(
    path: Path, geometry: dict[str, Any], horizon: float, step: int
) -> list[float]:
    zones = unary_union(
        [
            from_wkb(bytes.fromhex(crossing["region"]["wkb_le_hex"]))
            for crossing in geometry["facility"]["crossings"]
        ]
    )
    bins = [0.0] * (int(horizon // step) + 1)
    parquet = pq.ParquetFile(path)
    for batch in parquet.iter_batches(columns=[
        "entity_kind", "t_start", "t_end", "x0", "y0", "vx", "vy"
    ], batch_size=65_536):
        for row in batch.to_pylist():
            if row["entity_kind"] != 1:
                continue
            start, end = row["t_start"], row["t_end"]
            duration = end - start
            if duration <= 0:
                continue
            speed = math.hypot(row["vx"], row["vy"])
            origin = (row["x0"], row["y0"])
            if speed == 0:
                if zones.covers(Point(origin)):
                    _add_interval_to_bins(bins, start, end, horizon, step)
                continue
            finish = (origin[0] + duration * row["vx"], origin[1] + duration * row["vy"])
            line = LineString((origin, finish))
            length = line.length
            if length == 0:
                continue
            for part in _line_parts(line.intersection(zones)):
                first = line.project(Point(part.coords[0])) / length
                last = line.project(Point(part.coords[-1])) / length
                low, high = sorted((first, last))
                if high <= low:
                    continue
                interval = (start + low * duration, start + high * duration)
                _add_interval_to_bins(bins, interval[0], interval[1], horizon, step)
    return bins


def _event_cumulative(events: list[tuple[float, int]], epochs: list[int]) -> list[int]:
    ordered = sorted(events)
    index = 0
    count = 0
    values = []
    for epoch in epochs:
        while index < len(ordered) and ordered[index][0] <= epoch:
            count += ordered[index][1]
            index += 1
        values.append(count)
    return values


def _hash_rows(path: Path, columns: list[str], *, pedestrian_only: bool = False) -> str:
    digest = hashlib.sha256()
    parquet = pq.ParquetFile(path)
    for batch in parquet.iter_batches(columns=columns, batch_size=65_536):
        for row in batch.to_pylist():
            if pedestrian_only and row["entity_kind"] != 1:
                continue
            digest.update(canonical(row).encode())
            digest.update(b"\n")
    return digest.hexdigest()


def _parking_episodes(
    rows: list[dict[str, Any]], initial_buffers: list[str], horizon: float
) -> tuple[list[dict[str, Any]], int, int]:
    opened = {(robot, buffer): 0.0 for robot, buffer in enumerate(initial_buffers)}
    episodes: list[dict[str, Any]] = []
    entries = exits = 0
    for row in sorted(rows, key=lambda item: (item["time"], item["sequence_id"])):
        key = (row["robot_id"], row["buffer_id"])
        if row["event_kind"] == 0:
            entries += 1
            if key in opened:
                if row["time"] == 0:
                    continue
                raise ValueError(f"duplicate logical parking entry: {key}")
            opened[key] = row["time"]
        elif row["event_kind"] == 1:
            exits += 1
            if key not in opened:
                raise ValueError(f"logical parking exit lacks a matching entry: {key}")
            start = opened.pop(key)
            episodes.append(
                {
                    "episode_type": "parking",
                    "robot": key[0],
                    "buffer": key[1],
                    "start": start,
                    "end": row["time"],
                    "duration_s": row["time"] - start,
                    "horizon_censored": False,
                    "source": "buffer_events.parquet membership transitions",
                }
            )
        else:
            raise ValueError(f"unknown logical parking event kind: {row['event_kind']}")
    for key, start in sorted(opened.items()):
        episodes.append(
            {
                "episode_type": "parking",
                "robot": key[0],
                "buffer": key[1],
                "start": start,
                "end": horizon,
                "duration_s": horizon - start,
                "horizon_censored": True,
                "source": "initial configuration or buffer entry, censored at horizon",
            }
        )
    return episodes, entries, exits


def _order_class_metrics(
    record: dict[str, Any],
    production: list[dict[str, Any]],
    horizon: float,
) -> tuple[list[dict[str, Any]], float]:
    result = record["result"]
    condition = record["spec"]["condition"]
    initial_count = result["initial_wip"]
    releases = {row["job"]: row for row in production if row["outcome"] == "release"}
    final = {
        row["job"]: row
        for row in production
        if row["outcome"] in ("completion", "unfinished")
    }
    if set(releases) != set(final):
        raise ValueError(f"orders missing a terminal record: {record['run_id']}")
    class_by_job: dict[int, str] = {}
    for job in releases:
        ordinal = job - initial_count
        rush = (
            ordinal >= 0
            and condition["rush_fraction"] > 0
            and make_rng(record["scenario_seed"], "experiment.order.rush", (ordinal,)).random()
            < condition["rush_fraction"]
        )
        class_by_job[job] = "rush" if rush else "ordinary"
    rows = []
    class_totals = {"ordinary": {"holding": 0.0, "lateness": 0.0}, "rush": {"holding": 0.0, "lateness": 0.0}}
    for order_class in ("ordinary", "rush"):
        jobs = [job for job, value in class_by_job.items() if value == order_class]
        completed_rows = [
            (job, final[job])
            for job in jobs
            if final[job]["outcome"] == "completion"
        ]
        flow_times = [
            end["time"] - releases[job]["time"] for job, end in completed_rows
        ]
        completed_lateness = [
            max(0.0, end["time"] - end["deadline"]) for _, end in completed_rows
        ]
        fulfilled = [
            end["time"] <= end["deadline"] for _, end in completed_rows
        ]
        holding = sum(float(final[job]["holding"] or 0.0) for job in jobs)
        lateness = sum(float(final[job]["lateness"] or 0.0) for job in jobs)
        class_totals[order_class] = {"holding": holding, "lateness": lateness}
        rows.append(
            {
                "run_id": record["run_id"],
                "experiment": record["experiment"],
                "architecture": record["spec"]["architecture"],
                "replication": record["spec"]["replication"],
                "arrival_multiplier": condition["arrival_multiplier"],
                "operation_mean_multiplier": condition["operation_mean_multiplier"],
                "rush_fraction": condition["rush_fraction"],
                "rush_compression": condition["rush_compression"],
                "order_class": order_class,
                "class_available": bool(jobs),
                "availability_reason": (
                    "available"
                    if jobs
                    else "no released rush orders; rush-class performance is undefined"
                ),
                "released": len(jobs),
                "completed": len(completed_rows),
                "terminal_unfinished": len(jobs) - len(completed_rows),
                "completion_fraction": (
                    len(completed_rows) / len(jobs) if jobs else None
                ),
                "completed_flow_time_n": len(flow_times),
                "completed_flow_time_mean_s": mean(flow_times) if flow_times else None,
                "completed_flow_time_sd_s": stdev(flow_times) if len(flow_times) > 1 else None,
                "completed_lateness_mean_s": (
                    mean(completed_lateness) if completed_lateness else None
                ),
                "deadline_fulfilment_fraction": (
                    sum(fulfilled) / len(fulfilled) if fulfilled else None
                ),
                "holding_cost": holding if jobs else None,
                "lateness_cost": lateness if jobs else None,
                "holding_cost_per_released_order": holding / len(jobs) if jobs else None,
                "lateness_cost_per_released_order": lateness / len(jobs) if jobs else None,
            }
        )
    run_cost = result["costs"]
    residual = max(
        abs(class_totals["ordinary"][name] + class_totals["rush"][name] - run_cost[name])
        for name in ("holding", "lateness")
    )
    if residual > METRIC_TOLERANCE:
        raise ValueError(f"urgency-class costs do not reconcile for {record['run_id']}")
    return rows, residual


def analyze_run(
    record: dict[str, Any], grid_seconds: int = GRID_SECONDS
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    output = ROOT / record["output"]
    result = record["result"]
    config = result["configuration"]
    horizon = result["time"]
    reconstructed = reconstruct(record)
    production = pq.read_table(output / "production.parquet").to_pylist()
    execution = pq.read_table(output / "execution.parquet").to_pylist()
    buffer_rows = pq.read_table(output / "buffer_events.parquet").to_pylist()
    contacts = pq.read_table(output / "contact_episodes.parquet").to_pylist()
    passages = pq.read_table(output / "passage_violations.parquet").to_pylist()
    communication = pq.read_table(output / "communication.parquet").to_pylist()
    geometry = _read_json(output / "facility.json")
    robot_count = len(config["fleet"])
    initial_wip = result["initial_wip"]
    releases = [row for row in production if row["outcome"] == "release"]
    completions = [row for row in production if row["outcome"] == "completion"]
    unfinished = [row for row in production if row["outcome"] == "unfinished"]
    requests = [row for row in production if row["outcome"] == "request"]
    drops = [row for row in production if row["outcome"] == "dropoff_complete"]
    terminal_wip = conservation(initial_wip, len(releases) - initial_wip, len(completions))
    terminal_transport = len(requests) - len(drops)
    if (
        terminal_wip != result["terminal_wip"]
        or terminal_wip != len(unfinished)
        or terminal_transport != result["terminal_transport"]
        or len(requests) != result["transport_released"]
        or len(drops) != result["transport_completed"]
        or len(releases) != result["jobs_released"]
        or len(completions) != result["jobs_completed"]
    ):
        raise ValueError(f"production or transportation conservation failed: {record['run_id']}")

    pedestrian_intervals, pedestrian_episodes = _pedestrian_wait_intervals(execution, horizon)
    pedestrian_wait = sum(end - start for start, end in pedestrian_intervals)
    authoritative_wait = float(result["fleet"]["pedestrian_wait"])
    pedestrian_wait_residual = abs(pedestrian_wait - authoritative_wait)
    pedestrian_wait_available = pedestrian_wait_residual <= METRIC_TOLERANCE
    blocked_by_robot, blocked_episodes = _resource_block_intervals(execution, horizon)
    authoritative_blocked = {
        int(robot): float(seconds)
        for robot, seconds in result["fleet"]["blocked_seconds"].items()
    }
    blocked_residual = max(
        (
            abs(blocked_by_robot.get(robot, 0.0) - authoritative_blocked.get(robot, 0.0))
            for robot in set(blocked_by_robot) | set(authoritative_blocked)
        ),
        default=0.0,
    )
    blocked_available = blocked_residual <= METRIC_TOLERANCE

    epochs = list(range(0, int(horizon) + 1, grid_seconds))
    if epochs[-1] != horizon:
        raise ValueError("horizon is not an integer multiple of the presentation grid")
    production_counts = [
        (row["time"], 1 if row["outcome"] == "release" else -1)
        for row in production
        if row["outcome"] in ("release", "completion")
    ]
    transport_counts = [
        (row["time"], 1 if row["outcome"] == "request" else -1)
        for row in production
        if row["outcome"] in ("request", "dropoff_complete")
    ]
    completed_counts = [(row["time"], 1) for row in completions]
    initial_buffers = list(config["fleet"])
    parking_episodes, parking_entries, parking_exits = _parking_episodes(
        buffer_rows, initial_buffers, horizon
    )
    crossing_bins = _crossing_exposure_bins(
        output / "trajectories.parquet", geometry, horizon, grid_seconds
    )
    pedestrian_bins = _bins_for_intervals(pedestrian_intervals, horizon, grid_seconds)
    blocked_intervals = [
        (row["start"], row["end"])
        for row in blocked_episodes
        if row["duration_s"] > 0
    ]
    blocked_bins = (
        _bins_for_intervals(blocked_intervals, horizon, grid_seconds)
        if blocked_available
        else [None] * len(epochs)
    )
    pedestrian_wait_cumulative = (
        _cumulative(pedestrian_bins)
        if pedestrian_wait_available
        else [None] * len(epochs)
    )
    blocked_cumulative = (
        _cumulative(blocked_bins) if blocked_available else [None] * len(epochs)
    )
    exposure_cumulative = _cumulative(crossing_bins)
    completion_cumulative = _event_cumulative(completed_counts, epochs)
    wip = _event_cumulative(production_counts, epochs)
    backlog = _event_cumulative(transport_counts, epochs)
    if (
        abs(exposure_cumulative[-1] - reconstructed["pedestrian_crossing_exposure_s"])
        > METRIC_TOLERANCE
    ):
        raise ValueError(f"shared-region exposure did not reconcile: {record['run_id']}")
    if pedestrian_wait_available and abs(pedestrian_wait_cumulative[-1] - authoritative_wait) > METRIC_TOLERANCE:
        raise ValueError(f"pedestrian waiting time series did not reconcile: {record['run_id']}")
    if blocked_available and abs(blocked_cumulative[-1] - sum(authoritative_blocked.values())) > METRIC_TOLERANCE:
        raise ValueError(f"blocked time series did not reconcile: {record['run_id']}")

    series_by_time = {int(row["time"]): row for row in reconstructed["series"]}
    temporal = []
    for index, epoch in enumerate(epochs):
        costs = series_by_time[epoch]
        temporal.append(
            {
                "run_id": record["run_id"],
                "experiment": record["experiment"],
                "architecture": record["spec"]["architecture"],
                "replication": record["spec"]["replication"],
                "arrival_multiplier": record["spec"]["condition"]["arrival_multiplier"],
                "pedestrian": record["spec"]["condition"]["pedestrian"],
                "operation_mean_multiplier": record["spec"]["condition"]["operation_mean_multiplier"],
                "rush_fraction": record["spec"]["condition"]["rush_fraction"],
                "time_s": epoch,
                "production_wip": wip[index],
                "transport_backlog": backlog[index],
                "cumulative_completions": completion_cumulative[index],
                "cumulative_holding_cost": costs["holding"],
                "cumulative_lateness_cost": costs["lateness"],
                "cumulative_motion_cost": costs["motion"],
                "cumulative_pedestrian_wait_robot_s": pedestrian_wait_cumulative[index],
                "cumulative_resource_blocked_robot_s": blocked_cumulative[index],
                "cumulative_pedestrian_crossing_exposure_s": exposure_cumulative[index],
                "pedestrian_wait_temporal_available": pedestrian_wait_available,
                "resource_block_temporal_available": blocked_available,
            }
        )

    final_by_job = {
        row["job"]: row
        for row in production
        if row["outcome"] in ("completion", "unfinished")
    }
    completed_rows = [row for row in completions]
    release_time_by_job = {row["job"]: row["time"] for row in releases}
    flow_times = [
        row["time"] - release_time_by_job[row["job"]]
        for row in completed_rows
    ]
    completed_lateness = [
        max(0.0, row["time"] - row["deadline"]) for row in completed_rows
    ]
    fulfilled = [row["time"] <= row["deadline"] for row in completed_rows]
    external_completed = sum(row["job"] >= initial_wip for row in completed_rows)
    horizon_hours = horizon / 3600
    terminal_series = reconstructed["series"][-1]
    cost_residuals = {
        name: abs(terminal_series[name] - result["costs"][name])
        for name in COMPONENTS
    }
    cost_reconstruction_residual = max(cost_residuals.values())
    if cost_reconstruction_residual > METRIC_TOLERANCE:
        raise ValueError(f"offline cost reconstruction mismatch: {record['run_id']}")
    run_metrics: dict[str, Any] = {
        "run_id": record["run_id"],
        "experiment": record["experiment"],
        "wave": record["wave"],
        "architecture": record["spec"]["architecture"],
        "replication": record["spec"]["replication"],
        "scenario_seed": record["scenario_seed"],
        "arrival_multiplier": record["spec"]["condition"]["arrival_multiplier"],
        "pedestrian": record["spec"]["condition"]["pedestrian"],
        "operation_mean_multiplier": record["spec"]["condition"]["operation_mean_multiplier"],
        "rush_fraction": record["spec"]["condition"]["rush_fraction"],
        "rush_compression": record["spec"]["condition"]["rush_compression"],
        "horizon_s": horizon,
        "initial_wip": initial_wip,
        "external_arrivals": len(releases) - initial_wip,
        "completed_orders": len(completions),
        "external_completions": external_completed,
        "terminal_wip": terminal_wip,
        "unfinished_orders": len(unfinished),
        "production_conservation_residual": terminal_wip
        - (initial_wip + len(releases) - initial_wip - len(completions)),
        "time_average_wip": reconstructed["mean_wip"],
        "production_output_orders_per_hour": len(completions) / horizon_hours,
        "external_output_orders_per_hour": external_completed / horizon_hours,
        "completed_order_flow_time_n": len(flow_times),
        "completed_order_flow_time_mean_s": mean(flow_times) if flow_times else None,
        "completed_order_flow_time_sd_s": stdev(flow_times) if len(flow_times) > 1 else None,
        "completed_order_lateness_mean_s": (
            mean(completed_lateness) if completed_lateness else None
        ),
        "deadline_fulfilment_fraction": (
            sum(fulfilled) / len(fulfilled) if fulfilled else None
        ),
        "initial_transport": result["initial_transport"],
        "external_transport_releases": len(requests) - result["initial_transport"],
        "transport_releases": len(requests),
        "transport_completions": len(drops),
        "terminal_transport_backlog": terminal_transport,
        "transport_conservation_residual": terminal_transport - (len(requests) - len(drops)),
        "time_average_transport_backlog": reconstructed["mean_transport"],
        "holding": result["costs"]["holding"],
        "lateness": result["costs"]["lateness"],
        "motion": result["costs"]["motion"],
        "impulses": result["costs"].get("impulses", 0.0),
        "total_cost": sum(result["costs"].values()),
        "cost_reconstruction_residual": cost_reconstruction_residual,
        "holding_cost_residual": cost_residuals["holding"],
        "lateness_cost_residual": cost_residuals["lateness"],
        "motion_cost_residual": cost_residuals["motion"],
        "total_distance_m": sum(
            sum(pair) for pair in result["distance"].values()
        ),
        "loaded_distance_m": sum(pair[1] for pair in result["distance"].values()),
        "unloaded_distance_m": sum(pair[0] for pair in result["distance"].values()),
        "moving_robot_s": reconstructed["loaded_moving_s"] + reconstructed["unloaded_moving_s"],
        "loaded_moving_robot_s": reconstructed["loaded_moving_s"],
        "unloaded_moving_robot_s": reconstructed["unloaded_moving_s"],
        "fleet_moving_fraction": (
            (reconstructed["loaded_moving_s"] + reconstructed["unloaded_moving_s"])
            / (robot_count * horizon)
        ),
        "handling_robot_s": reconstructed["handling_s"],
        "pedestrian_wait_robot_s": authoritative_wait,
        "pedestrian_wait_reconstruction_residual_s": pedestrian_wait_residual,
        "pedestrian_wait_temporal_available": pedestrian_wait_available,
        "resource_blocked_robot_s": sum(authoritative_blocked.values()),
        "resource_block_reconstruction_max_robot_residual_s": blocked_residual,
        "resource_block_temporal_available": blocked_available,
        "persistent_cycle_detections": result["fleet"]["deadlocks"],
        "persistent_cycle_detection_rows": sum(
            row["outcome"] == "persistent_cycle" for row in execution
        ),
        "protective_separation_episodes": len(contacts),
        "protective_separation_violations": sum(
            row["min_separation"] < row["required_separation"] for row in contacts
        ),
        "protective_separation_violation_s": sum(
            row["duration"]
            for row in contacts
            if row["min_separation"] < row["required_separation"]
        ),
        "passage_capacity_episodes": len(passages),
        "passage_capacity_violation_s": sum(row["duration"] for row in passages),
        "logical_parking_entries": parking_entries,
        "logical_parking_exits": parking_exits,
        "logical_parking_dwell_robot_s": sum(
            row["duration_s"] for row in parking_episodes
        ),
        "logical_parking_open_at_horizon": sum(
            row["horizon_censored"] for row in parking_episodes
        ),
        "optimizer_calls": result["optimizer"].get("calls", 0),
        "optimizer_cpu_s": result["optimizer"].get("optimizer_ns", 0) / 1e9,
        "optimizer_candidate_count": result["optimizer"].get("candidates", 0),
        "optimizer_route_changes": result["optimizer"].get("route_changes", 0),
        "communication_records": len(communication),
        "communication_transactions": sum(row["kind"] == "transaction" for row in communication),
        "communication_state_records": sum(row["kind"] == "state" for row in communication),
        "communication_generated": sum(row["observation"] == "generated" for row in communication),
        "communication_delivered": sum(row["observation"] == "delivered" for row in communication),
        "communication_delivered_stale": sum(
            row["observation"] == "delivered_stale" for row in communication
        ),
        "communication_delivery_latency_mean_s": None,
        "communication_delivery_latency_p95_s": None,
        "communication_delivery_latency_max_s": None,
        "information_age_at_decision_available": False,
        "runtime_seconds": record["runtime_seconds"],
        "output": record["output"],
    }
    for station, values in reconstructed["stations"].items():
        run_metrics[f"station_{station}_processing_s"] = values["processing_s"]
        run_metrics[f"station_{station}_occupancy_fraction"] = (
            values["processing_s"] / horizon
        )
        run_metrics[f"station_{station}_ready_queue_order_s"] = values["queue_order_s"]
        run_metrics[f"station_{station}_mean_ready_queue_orders"] = (
            values["queue_order_s"] / horizon
        )
    delays = sorted(
        row["available"] - row["generated"]
        for row in communication
        if row["observation"] in ("delivered", "delivered_stale")
    )
    if delays:
        run_metrics["communication_delivery_latency_mean_s"] = mean(delays)
        run_metrics["communication_delivery_latency_p95_s"] = delays[
            min(len(delays) - 1, math.ceil(0.95 * len(delays)) - 1)
        ]
        run_metrics["communication_delivery_latency_max_s"] = max(delays)

    order_classes, class_cost_residual = _order_class_metrics(record, production, horizon)
    class_hash = hashlib.sha256(
        canonical(
            sorted(
                job
                for job, row in final_by_job.items()
                if row["outcome"] == "unfinished"
            )
        ).encode()
    ).hexdigest()
    run_metrics["class_cost_reconciliation_residual"] = class_cost_residual
    run_metrics["terminal_unfinished_job_id_sha256"] = class_hash

    cycle_episodes: list[dict[str, Any]] = []
    for index, row in enumerate(
        (event for event in execution if event["outcome"] == "persistent_cycle"), start=1
    ):
        diagnostic = None
        parse_error = None
        if row["reason"]:
            try:
                parsed = json.loads(row["reason"])
                diagnostic = parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError as error:
                parse_error = str(error)
        onset = diagnostic.get("onset") if diagnostic else None
        cycle_episodes.append(
            {
                "run_id": record["run_id"],
                "episode_type": "persistent_cycle_detection",
                "detection_id": f"{record['run_id']}:cycle-detection:{index:04d}",
                "detection_time_s": row["time"],
                "onset_time_s": onset,
                "cycle_age_at_detection_s": (
                    row["time"] - onset if isinstance(onset, (float, int)) else None
                ),
                "resolution_time_s": None,
                "resolved_duration_s": None,
                "participants": diagnostic.get("participants") if diagnostic else None,
                "wait_for": diagnostic.get("wait_for") if diagnostic else None,
                "resource_owners": diagnostic.get("resource_owners") if diagnostic else None,
                "recent_events": diagnostic.get("recent_events") if diagnostic else None,
                "diagnostic_json": diagnostic,
                "diagnostic_parse_error": parse_error,
            }
        )
    if len(cycle_episodes) != result["fleet"]["deadlocks"]:
        raise ValueError(f"persistent-cycle detection count mismatch: {record['run_id']}")

    contact_episodes = [
        {
            "run_id": record["run_id"],
            "episode_type": "protective_separation",
            "start": row["t_start"],
            "end": row["t_end"],
            "duration_s": row["duration"],
            "entity_a": [row["entity_a_kind"], row["entity_a_id"]],
            "entity_b": [row["entity_b_kind"], row["entity_b_id"]],
            "minimum_separation_m": row["min_separation"],
            "required_separation_m": row["required_separation"],
            "violation": row["min_separation"] < row["required_separation"],
            "termination_reason": row["termination_reason"],
            "horizon_censored": False,
        }
        for row in contacts
    ]
    passage_episodes = [
        {
            "run_id": record["run_id"],
            "episode_type": "passage_capacity",
            "resource": row["resource_id"],
            "start": row["t_start"],
            "end": row["t_end"],
            "duration_s": row["duration"],
            "peak_occupancy": row["peak_occupancy"],
            "horizon_censored": row["horizon_censored"],
        }
        for row in passages
    ]
    parking_episodes = [
        {"run_id": record["run_id"], **episode} for episode in parking_episodes
    ]
    blocked_episodes = [
        {"run_id": record["run_id"], **episode} for episode in blocked_episodes
    ]
    pedestrian_episodes = [
        {"run_id": record["run_id"], **episode} for episode in pedestrian_episodes
    ]
    episode_rows = (
        cycle_episodes
        + contact_episodes
        + passage_episodes
        + parking_episodes
        + blocked_episodes
        + pedestrian_episodes
    )
    exogenous = {
        "release_rows": sorted(
            [
                {
                    key: row.get(key)
                    for key in (
                        "job",
                        "time",
                        "release",
                        "original_deadline",
                        "holding_rate",
                        "lateness_weight",
                        "origin",
                        "destination",
                        "station",
                    )
                }
                for row in releases
            ],
            key=lambda row: row["job"],
        ),
        "service_samples": {
            (row["job"], row["step"], row["outcome"]): row["detail"]
            for row in production
            if row["outcome"] in ("processing_start", "pickup_start", "dropoff_start")
        },
        "pedestrian_trajectory_hash": _hash_rows(
            output / "trajectories.parquet",
            ["entity_kind", "entity_id", "generation", "t_start", "t_end", "x0", "y0", "vx", "vy"],
            pedestrian_only=True,
        ),
        "workforce_hash": _hash_rows(
            output / "workforce.parquet",
            [
                "time", "observation", "trip_id", "pedestrian_id", "origin", "destination",
                "active", "receiving", "A", "B", "C", "D", "dispatch", "break_room",
                "staff_entrance",
            ],
        ),
    }
    auxiliary = {
        "cycle_episodes": cycle_episodes,
        "episodes": episode_rows,
        "order_classes": order_classes,
        "exogenous": exogenous,
        "temporal": temporal,
        "windows": reconstructed["disturbance_windows"],
        "availability": {
            "pedestrian_wait_temporal": pedestrian_wait_available,
            "resource_block_temporal": blocked_available,
            "pedestrian_wait_reconstruction_residual_s": pedestrian_wait_residual,
            "resource_block_reconstruction_max_robot_residual_s": blocked_residual,
            "class_cost_residual": class_cost_residual,
        },
    }
    return run_metrics, temporal, episode_rows, auxiliary


def _service_sample_residual(
    phase: str,
    left: float,
    right: float,
    left_multiplier: float,
    right_multiplier: float,
    *,
    compare_service_scale: bool,
) -> tuple[float, bool]:
    if compare_service_scale and phase == "processing_start":
        return abs(left / left_multiplier - right / right_multiplier), True
    return abs(left - right), False


def verify_treatment_pairing(
    records: list[dict[str, Any]], auxiliary: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    indexed = {
        (
            row["experiment"],
            row["spec"]["architecture"],
            row["spec"]["replication"],
            canonical(row["spec"]["condition"]),
        ): row
        for row in records
    }
    output: list[dict[str, Any]] = []

    def compare(
        experiment: str,
        left: dict[str, Any],
        right: dict[str, Any],
        comparison: str,
        *,
        compare_pedestrians: bool,
        compare_service_scale: bool,
    ) -> None:
        left_aux = auxiliary[left["run_id"]]["exogenous"]
        right_aux = auxiliary[right["run_id"]]["exogenous"]
        left_rows = left_aux["release_rows"]
        right_rows = right_aux["release_rows"]
        fields = (
            ("job", "time", "release", "original_deadline", "holding_rate", "lateness_weight",
             "origin", "destination", "station")
            if experiment == "experiment1"
            else ("job", "time", "release", "holding_rate", "lateness_weight",
                  "origin", "destination", "station")
        )
        projected_left = [{key: row[key] for key in fields} for row in left_rows]
        projected_right = [{key: row[key] for key in fields} for row in right_rows]
        if projected_left != projected_right:
            raise ValueError(f"matched order arrivals differ for {comparison}")
        if compare_pedestrians and (
            left_aux["pedestrian_trajectory_hash"] != right_aux["pedestrian_trajectory_hash"]
            or left_aux["workforce_hash"] != right_aux["workforce_hash"]
        ):
            raise ValueError(f"matched pedestrian exogenous realizations differ for {comparison}")
        left_samples = left_aux["service_samples"]
        right_samples = right_aux["service_samples"]
        shared = left_samples.keys() & right_samples.keys()
        left_multiplier = left["spec"]["condition"]["operation_mean_multiplier"]
        right_multiplier = right["spec"]["condition"]["operation_mean_multiplier"]
        max_operation_normalized_residual = 0.0
        max_fixed_scale_residual = 0.0
        for key in shared:
            residual, normalized = _service_sample_residual(
                key[2],
                left_samples[key],
                right_samples[key],
                left_multiplier,
                right_multiplier,
                compare_service_scale=compare_service_scale,
            )
            if normalized:
                max_operation_normalized_residual = max(
                    max_operation_normalized_residual, residual
                )
            else:
                max_fixed_scale_residual = max(max_fixed_scale_residual, residual)
        tolerance = 1e-9
        if max(max_operation_normalized_residual, max_fixed_scale_residual) > tolerance:
            raise ValueError(
                f"matched service variates differ for {comparison}: "
                f"operation={max_operation_normalized_residual}, "
                f"fixed_scale={max_fixed_scale_residual}"
            )
        output.append(
            {
                "comparison": comparison,
                "experiment": experiment,
                "left_run_id": left["run_id"],
                "right_run_id": right["run_id"],
                "release_count": len(left_rows),
                "shared_service_samples": len(shared),
                "left_only_service_samples": len(left_samples.keys() - right_samples.keys()),
                "right_only_service_samples": len(right_samples.keys() - left_samples.keys()),
                "operation_scale_normalized_max_residual": max_operation_normalized_residual,
                "fixed_scale_service_max_residual_s": max_fixed_scale_residual,
                "pedestrian_trajectory_matched": compare_pedestrians,
                "workforce_matched": compare_pedestrians,
                "passed": True,
            }
        )

    for record in records:
        spec = record["spec"]
        condition = spec["condition"]
        if record["experiment"] == "experiment1" and condition["pedestrian"] == "nominal":
            other_condition = dict(condition, pedestrian="no-trips")
            other = indexed[
                ("experiment1", spec["architecture"], spec["replication"], canonical(other_condition))
            ]
            compare(
                "experiment1",
                record,
                other,
                f"pedestrian:{spec['architecture']}:r{spec['replication']}:a{condition['arrival_multiplier']}",
                compare_pedestrians=False,
                compare_service_scale=False,
            )
    experiment2_records = [row for row in records if row["experiment"] == "experiment2"]
    for record in experiment2_records:
        spec = record["spec"]
        condition = spec["condition"]
        if condition["rush_fraction"] == 0.0:
            other_condition = dict(condition, rush_fraction=0.1, rush_compression=0.5)
            other = indexed[
                ("experiment2", spec["architecture"], spec["replication"], canonical(other_condition))
            ]
            compare(
                "experiment2",
                record,
                other,
                f"urgency:{spec['architecture']}:r{spec['replication']}:m{condition['operation_mean_multiplier']}",
                compare_pedestrians=True,
                compare_service_scale=False,
            )
        if condition["operation_mean_multiplier"] == 26.785714285714285:
            for other_multiplier in (53.57142857142857, 75.89285714285714):
                other_condition = dict(condition, operation_mean_multiplier=other_multiplier)
                other = indexed[
                    ("experiment2", spec["architecture"], spec["replication"], canonical(other_condition))
                ]
                compare(
                    "experiment2",
                    record,
                    other,
                    f"processing-load:{spec['architecture']}:r{spec['replication']}:rush{condition['rush_fraction']}:m{other_multiplier}",
                    compare_pedestrians=True,
                    compare_service_scale=True,
                )
    if len([row for row in output if row["comparison"].startswith("pedestrian:")]) != 96:
        raise ValueError("pedestrian matching table does not contain 96 architecture-condition pairs")
    if len([row for row in output if row["comparison"].startswith("urgency:")]) != 72:
        raise ValueError("rush matching table does not contain 72 architecture-condition pairs")
    if len([row for row in output if row["comparison"].startswith("processing-load:")]) != 96:
        raise ValueError("processing-load matching table does not contain 96 architecture-condition pairs")
    return output


def _condition_dict(row: dict[str, Any]) -> dict[str, Any]:
    return row["spec"]["condition"]


def build_pairs(
    records: list[dict[str, Any]], metrics: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    indexed = {
        (
            row["experiment"],
            row["architecture"],
            row["replication"],
            canonical({k: row[k] for k in (
                "arrival_multiplier", "pedestrian", "operation_mean_multiplier",
                "rush_fraction", "rush_compression",
            )}),
        ): row
        for row in metrics
    }
    pair_rows = []
    for record in records:
        if record["spec"]["architecture"] != "centralized":
            continue
        m = next(row for row in metrics if row["run_id"] == record["run_id"])
        condition = _condition_dict(record)
        other = indexed[
            (
                record["experiment"],
                "decentralized",
                record["spec"]["replication"],
                canonical({k: condition.get(k) for k in (
                    "arrival_multiplier", "pedestrian", "operation_mean_multiplier",
                    "rush_fraction", "rush_compression",
                )}),
            )
        ]
        row = {
            "experiment": record["experiment"],
            "replication": record["spec"]["replication"],
            **condition,
            "centralized_run_id": m["run_id"],
            "decentralized_run_id": other["run_id"],
            "centralized_total_cost": m["total_cost"],
            "decentralized_total_cost": other["total_cost"],
        }
        row["difference_total"] = row["decentralized_total_cost"] - row["centralized_total_cost"]
        for component in COMPONENTS:
            row[f"centralized_{component}"] = m[component]
            row[f"decentralized_{component}"] = other[component]
            row[f"difference_{component}"] = other[component] - m[component]
        residual = row["difference_total"] - sum(row[f"difference_{name}"] for name in COMPONENTS)
        row["component_difference_sum_residual"] = residual
        if abs(residual) > METRIC_TOLERANCE:
            raise ValueError(f"paired component differences do not sum: {row}")
        pair_rows.append(row)
    if len(pair_rows) != 168:
        raise ValueError(f"expected 168 architectural pairs, found {len(pair_rows)}")

    pair_summaries = []
    pair_group_keys = (
        "experiment", "arrival_multiplier", "pedestrian",
        "operation_mean_multiplier", "rush_fraction", "rush_compression",
    )
    for key_values, values in _group(pair_rows, pair_group_keys).items():
        keys = dict(zip(pair_group_keys, key_values, strict=True))
        for metric in ("difference_total", *(f"difference_{name}" for name in COMPONENTS)):
            stats = summarize([row[metric] for row in values])
            pair_summaries.append(
                {
                    **keys,
                    "metric": metric,
                    **stats,
                    "mean_centralized_total_cost": mean(row["centralized_total_cost"] for row in values),
                    "mean_decentralized_total_cost": mean(row["decentralized_total_cost"] for row in values),
                }
            )

    interactions = []
    pair_index = {
        (
            row["experiment"],
            row["replication"],
            row["arrival_multiplier"],
            row["pedestrian"],
            row["operation_mean_multiplier"],
            row["rush_fraction"],
        ): row
        for row in pair_rows
    }
    for replication in sorted({row["replication"] for row in pair_rows}):
        for alpha in (0.5, 1.0, 1.5, 2.0):
            reference = pair_index[
                ("experiment1", replication, alpha, "no-trips", 1.0, 0.0)
            ]
            treatment = pair_index[
                ("experiment1", replication, alpha, "nominal", 1.0, 0.0)
            ]
            interactions.append(
                _interaction_row(
                    "experiment1",
                    replication,
                    alpha,
                    None,
                    "pedestrian",
                    reference,
                    treatment,
                )
            )
        for multiplier, load in (
            (26.785714285714285, 0.30),
            (53.57142857142857, 0.60),
            (75.89285714285714, 0.85),
        ):
            reference = pair_index[
                ("experiment2", replication, 1.0, "nominal", multiplier, 0.0)
            ]
            treatment = pair_index[
                ("experiment2", replication, 1.0, "nominal", multiplier, 0.1)
            ]
            interactions.append(
                _interaction_row(
                    "experiment2",
                    replication,
                    1.0,
                    load,
                    "urgency",
                    reference,
                    treatment,
                    operation_mean_multiplier=multiplier,
                )
            )
    if len(interactions) != 84:
        raise ValueError(f"expected 84 four-realization contrasts, found {len(interactions)}")
    interaction_summaries = []
    interaction_group_keys = (
        "experiment", "factor", "arrival_multiplier", "offered_load",
        "operation_mean_multiplier",
    )
    for key_values, values in _group(interactions, interaction_group_keys).items():
        keys = dict(zip(interaction_group_keys, key_values, strict=True))
        for metric in ("interaction_total", *(f"interaction_{name}" for name in COMPONENTS)):
            interaction_summaries.append(
                {**keys, "metric": metric, **summarize([row[metric] for row in values])}
            )
    return pair_rows, pair_summaries, interactions + interaction_summaries


def _synthetic_factorial_cardinalities() -> dict[str, int]:
    records: list[dict[str, Any]] = []
    metrics: list[dict[str, Any]] = []
    conditions = [
        (
            "experiment1",
            {
                "arrival_multiplier": alpha,
                "pedestrian": pedestrian,
                "operation_mean_multiplier": 1.0,
                "rush_fraction": 0.0,
                "rush_compression": 1.0,
            },
        )
        for alpha in (0.5, 1.0, 1.5, 2.0)
        for pedestrian in ("nominal", "no-trips")
    ] + [
        (
            "experiment2",
            {
                "arrival_multiplier": 1.0,
                "pedestrian": "nominal",
                "operation_mean_multiplier": multiplier,
                "rush_fraction": rush,
                "rush_compression": compression,
            },
        )
        for multiplier in (26.785714285714285, 53.57142857142857, 75.89285714285714)
        for rush, compression in ((0.0, 1.0), (0.1, 0.5))
    ]
    for experiment, condition in conditions:
        for replication in range(100, 112):
            for architecture in ARCHITECTURES:
                run_id = f"{architecture[0]}-{experiment}-{replication}-{len(records)}"
                spec = {
                    "architecture": architecture,
                    "replication": replication,
                    "condition": condition,
                }
                records.append(
                    {
                        "experiment": experiment,
                        "run_id": run_id,
                        "spec": spec,
                    }
                )
                holding = float(replication + condition["arrival_multiplier"])
                lateness = float(condition["operation_mean_multiplier"] / 10)
                motion = float(architecture == "decentralized")
                metrics.append(
                    {
                        "experiment": experiment,
                        "run_id": run_id,
                        "architecture": architecture,
                        "replication": replication,
                        **condition,
                        "holding": holding,
                        "lateness": lateness,
                        "motion": motion,
                        "total_cost": holding + lateness + motion,
                    }
                )
    pairs, pair_summaries, combined = build_pairs(records, metrics)
    interactions = [row for row in combined if "interaction_total" in row]
    interaction_summaries = [row for row in combined if "metric" in row]
    result = {
        "runs": len(records),
        "architectural_pairs": len(pairs),
        "condition_metric_summaries": len(pair_summaries),
        "four_realization_interactions": len(interactions),
        "interaction_metric_summaries": len(interaction_summaries),
    }
    if result != {
        "runs": 336,
        "architectural_pairs": 168,
        "condition_metric_summaries": 56,
        "four_realization_interactions": 84,
        "interaction_metric_summaries": 28,
    }:
        raise ValueError(f"synthetic factorial cardinalities failed: {result}")
    return result


def _interaction_row(
    experiment: str,
    replication: int,
    arrival_multiplier: float,
    offered_load: float | None,
    factor: str,
    reference: dict[str, Any],
    treatment: dict[str, Any],
    operation_mean_multiplier: float | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "experiment": experiment,
        "factor": factor,
        "replication": replication,
        "arrival_multiplier": arrival_multiplier,
        "offered_load": offered_load,
        "operation_mean_multiplier": operation_mean_multiplier,
        "reference_run_pair": [reference["centralized_run_id"], reference["decentralized_run_id"]],
        "treatment_run_pair": [treatment["centralized_run_id"], treatment["decentralized_run_id"]],
        "reference_difference_total": reference["difference_total"],
        "treatment_difference_total": treatment["difference_total"],
        "interaction_total": treatment["difference_total"] - reference["difference_total"],
    }
    for component in COMPONENTS:
        row[f"reference_difference_{component}"] = reference[f"difference_{component}"]
        row[f"treatment_difference_{component}"] = treatment[f"difference_{component}"]
        row[f"interaction_{component}"] = (
            treatment[f"difference_{component}"] - reference[f"difference_{component}"]
        )
    row["component_interaction_sum_residual"] = row["interaction_total"] - sum(
        row[f"interaction_{component}"] for component in COMPONENTS
    )
    if abs(row["component_interaction_sum_residual"]) > METRIC_TOLERANCE:
        raise ValueError(f"interaction component differences do not sum: {row}")
    return row


def _group(
    rows: list[dict[str, Any]], keys: tuple[str, ...]
) -> dict[tuple[Any, ...], list[dict[str, Any]]]:
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[tuple(row.get(key) for key in keys)].append(row)
    return dict(groups)


def _condition_summaries(metrics: list[dict[str, Any]]) -> list[dict[str, Any]]:
    factors = (
        "experiment", "architecture", "arrival_multiplier", "pedestrian",
        "operation_mean_multiplier", "rush_fraction", "rush_compression",
    )
    groups = _group(metrics, factors)
    excluded = {"run_id", "wave", "replication", "scenario_seed", "output"}
    rows = []
    for key_values, members in groups.items():
        keys = dict(zip(factors, key_values, strict=True))
        for metric in members[0]:
            if metric in excluded or metric in factors:
                continue
            values = [row[metric] for row in members if isinstance(row.get(metric), (int, float)) and not isinstance(row[metric], bool)]
            if not values:
                continue
            rows.append({**keys, "metric": metric, **summarize([float(value) for value in values])})
    return rows


def _temporal_summaries(rows: list[dict[str, Any]], group_keys: tuple[str, ...]) -> list[dict[str, Any]]:
    metric_names = (
        "production_wip",
        "transport_backlog",
        "cumulative_completions",
        "cumulative_holding_cost",
        "cumulative_lateness_cost",
        "cumulative_motion_cost",
        "cumulative_pedestrian_wait_robot_s",
        "cumulative_resource_blocked_robot_s",
        "cumulative_pedestrian_crossing_exposure_s",
    )
    summaries = []
    groups = _group(rows, (*group_keys, "time_s"))
    for key_values, members in groups.items():
        keys = dict(zip((*group_keys, "time_s"), key_values, strict=True))
        for metric in metric_names:
            values = [row[metric] for row in members if isinstance(row[metric], (int, float))]
            summaries.append({**keys, "metric": metric, **summarize([float(value) for value in values])})
    return summaries


def _temporal_differences(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    index = {
        (
            row["architecture"], row["replication"], row["arrival_multiplier"],
            row["pedestrian"], row["time_s"],
        ): row
        for row in rows
        if row["experiment"] == "experiment1"
    }
    differences = []
    for row in rows:
        if row["experiment"] != "experiment1" or row["pedestrian"] != "nominal":
            continue
        other = index[
            (
                row["architecture"], row["replication"], row["arrival_multiplier"],
                "no-trips", row["time_s"],
            )
        ]
        diff = {}
        for key in (
            "production_wip", "transport_backlog", "cumulative_completions",
            "cumulative_holding_cost", "cumulative_lateness_cost",
            "cumulative_motion_cost", "cumulative_pedestrian_wait_robot_s",
            "cumulative_resource_blocked_robot_s",
            "cumulative_pedestrian_crossing_exposure_s",
        ):
            left, right = row[key], other[key]
            diff[key] = left - right if isinstance(left, (int, float)) and isinstance(right, (int, float)) else None
        differences.append(
            {
                "experiment": "experiment1",
                "architecture": row["architecture"],
                "replication": row["replication"],
                "arrival_multiplier": row["arrival_multiplier"],
                "time_s": row["time_s"],
                **{f"nominal_minus_no_trips_{key}": value for key, value in diff.items()},
            }
        )
    values = []
    metric_names = [key for key in differences[0] if key.startswith("nominal_minus_no_trips_")]
    groups = _group(differences, ("architecture", "arrival_multiplier", "time_s"))
    for key_values, members in groups.items():
        keys = dict(zip(("architecture", "arrival_multiplier", "time_s"), key_values, strict=True))
        for metric in metric_names:
            observed = [row[metric] for row in members if isinstance(row[metric], (int, float))]
            values.append({**keys, "metric": metric, **summarize([float(x) for x in observed])})
    return differences, values


def _phase_windows(
    temporal: list[dict[str, Any]], step: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    endpoints: dict[tuple[str, int, float, str, int], dict[str, Any]] = {}
    for row in temporal:
        if row["experiment"] == "experiment1":
            endpoints[
                (
                    row["architecture"],
                    row["replication"],
                    row["arrival_multiplier"],
                    row["pedestrian"],
                    row["time_s"],
                )
            ] = row
    windows = []
    for start, end, phase in DEFAULT_TIMETABLE:
        if phase not in (Regime.COFFEE_OUT, Regime.LUNCH_OUT, Regime.RETURN):
            continue
        followup = min(HORIZON, end + 600)
        for architecture in ARCHITECTURES:
            for replication in range(100, 112):
                for alpha in (0.5, 1.0, 1.5, 2.0):
                    for pedestrian in ("nominal", "no-trips"):
                        points = [
                            endpoints[(architecture, replication, alpha, pedestrian, int(t))]
                            for t in (start, end, followup)
                        ]
                        for metric in (
                            "production_wip",
                            "transport_backlog",
                            "cumulative_completions",
                            "cumulative_holding_cost",
                            "cumulative_lateness_cost",
                            "cumulative_motion_cost",
                            "cumulative_pedestrian_wait_robot_s",
                            "cumulative_resource_blocked_robot_s",
                            "cumulative_pedestrian_crossing_exposure_s",
                        ):
                            windows.append(
                                {
                                    "architecture": architecture,
                                    "replication": replication,
                                    "arrival_multiplier": alpha,
                                    "pedestrian": pedestrian,
                                    "phase": phase.value,
                                    "phase_start_s": int(start),
                                    "phase_end_s": int(end),
                                    "followup_end_s": int(followup),
                                    "metric": metric,
                                    "at_start": points[0][metric],
                                    "at_phase_end": points[1][metric],
                                    "at_followup_end": points[2][metric],
                                }
                            )
    index = {
        (
            row["architecture"], row["replication"], row["arrival_multiplier"],
            row["pedestrian"], row["phase_start_s"], row["phase"], row["metric"],
        ): row
        for row in windows
    }
    differences = []
    for row in windows:
        if row["pedestrian"] != "nominal":
            continue
        reference = index[
            (
                row["architecture"], row["replication"], row["arrival_multiplier"],
                "no-trips", row["phase_start_s"], row["phase"], row["metric"],
            )
        ]
        for endpoint in ("at_start", "at_phase_end", "at_followup_end"):
            a, b = row[endpoint], reference[endpoint]
            differences.append(
                {
                    **{
                        key: row[key]
                        for key in (
                            "architecture", "replication", "arrival_multiplier",
                            "phase", "phase_start_s", "phase_end_s", "followup_end_s",
                            "metric",
                        )
                    },
                    "endpoint": endpoint,
                    "nominal_minus_no_trips": (
                        a - b if isinstance(a, (int, float)) and isinstance(b, (int, float)) else None
                    ),
                }
            )
    summaries = []
    for key_values, members in _group(
        differences,
        ("architecture", "arrival_multiplier", "phase_start_s", "phase", "metric", "endpoint"),
    ).items():
        values = [row["nominal_minus_no_trips"] for row in members if row["nominal_minus_no_trips"] is not None]
        summaries.append(
            {
                **dict(zip(
                    ("architecture", "arrival_multiplier", "phase_start_s", "phase", "metric", "endpoint"),
                    key_values,
                    strict=True,
                )),
                **summarize(values),
            }
        )
    return windows, summaries


def _specification(catalogue_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    facility = build_facility()
    catalogue = RouteCatalogue.load(catalogue_path, facility)
    condition = OperatingCondition()
    operation = ErlangService(2, 1 / (6 * condition.operation_mean_multiplier))
    handling = ErlangService(2, 1)
    economics = Economics(math.log(2) / 60, 4, 0.5)
    transport = TransportEstimate(
        0, 0, facility.physical.robot_speed, 1, handling.mean, handling.mean
    )
    config = Configuration()
    arrival_rate = 0.4 * RATE_LOW + 0.6 * RATE_HIGH
    workload = []
    for multiplier, label in (
        (26.785714285714285, 0.30),
        (53.57142857142857, 0.60),
        (75.89285714285714, 0.85),
    ):
        data = offered_workload(
            arrival_rate,
            catalogue=catalogue,
            robot_count=5,
            robot_speed=facility.physical.robot_speed,
            operation_mean=12 * multiplier,
            operation_capacity=1,
            pickup_mean=handling.mean,
            dropoff_mean=handling.mean,
        )
        workload.append(
            {
                "operation_mean_multiplier": multiplier,
                "operation_mean_s": 12 * multiplier,
                "prescribed_label": label,
                "maximum_station_offered_load": data["maximum_station_offered_load"],
                "station_loads": data["stations"],
                "stationary_arrival_rate_per_s": arrival_rate,
                "stationary_arrivals_per_hour": 3600 * arrival_rate,
                "template_count": data["template_count"],
                "operations_per_order_per_station": data["template_probability"],
                "aggregate_station_load_sum": sum(
                    station["offered_load"] for station in data["stations"].values()
                ),
            }
        )
    if any(
        abs(row["maximum_station_offered_load"] - row["prescribed_label"]) > 1e-12
        for row in workload
    ):
        raise ValueError("offered processing-load treatment labels did not reproduce")
    templates = [
        {
            "ordinal": index,
            "transport": {"origin": origin, "destination": destination},
            "processing": {"station": destination},
            "transport_legs_per_order": 1,
            "processing_operations_per_order": 1,
            "station_capacity": 1,
        }
        for index, (origin, destination) in enumerate(FLOWS)
    ]
    facility_spec = {
        "robot_graph_vertices": len(facility.robot.vertices),
        "robot_graph_directed_edges": len(facility.robot.edges),
        "pedestrian_graph_vertices": len(facility.pedestrian.vertices),
        "pedestrian_graph_directed_edges": len(facility.pedestrian.edges),
        "passage": {
            "identifier": facility.passage.identifier,
            "width_m": facility.passage.width,
            "capacity": facility.passage.capacity,
            "entrances": list(facility.passage.entrances),
            "edges": list(facility.passage.edges),
            "geometry_wkt": facility.passage.region.wkt,
        },
        "shared_regions": [
            {
                "identifier": crossing.identifier,
                "geometry_wkt": crossing.region.wkt,
                "robot_edges": list(crossing.robot_edges),
                "pedestrian_edges": list(crossing.pedestrian_edges),
                "pedestrian_precedence": crossing.pedestrian_precedence,
            }
            for crossing in facility.crossings
        ],
        "buffer_capacities": {buffer.identifier: buffer.capacity for buffer in facility.buffers},
        "initial_parking_buffers_for_five_robots": list(initial_parking(facility, 5)),
        "physical": {
            "robot_count": 5,
            "robot_speed_m_s": facility.physical.robot_speed,
            "robot_radius_m": facility.physical.robot_radius,
            "robot_separation_margin_m": facility.physical.robot_separation_margin,
            "required_robot_separation_m": facility.physical.robot_separation,
            "robot_sensing_radius_m": 12.0,
        },
    }
    spec = {
        "campaign_horizon_s": HORIZON,
        "external_flow_templates": templates,
        "initial_wip": {
            "order_count": 3,
            "transport_request_count": 2,
            "routes": "recorded effective configuration; IDs 0-2",
        },
        "processing_resource_model": "one nonpreemptive station service at a time per station",
        "production_station_count": len({destination for _, destination in FLOWS}),
        "processing_resource_capacity_per_station": 1,
        "arrival_process": {
            "low_rate_per_s": RATE_LOW,
            "high_rate_per_s": RATE_HIGH,
            "modulation_transition_rates_per_s": [1 / 600, 1 / 900],
            "finite_day_initial_regime": 0,
            "stationary_probabilities_for_load_calibration": [0.4, 0.6],
            "stationary_mean_rate_per_s_for_offered_load": arrival_rate,
            "note": "The finite-day source starts in regime 0; this stationary mean is the ex-ante workload calibration, not realized utilization.",
        },
        "offered_processing_loads": workload,
        "economics": {
            "holding_rate_per_s": 1.0,
            "lateness_weight": 2.0,
            "beta_per_s": economics.beta,
            "lateness_multiplier": economics.multiplier,
            "marginal_lateness_cap_s": economics.cap,
            "motion_coefficient_eta": economics.eta,
            "nominal_deadline_allowance_multiplier": 2.0,
            "rush_fraction": 0.1,
            "rush_deadline_allowance_multiplier": 2 * 0.5,
            "rush_compression_factor": 0.5,
            "unit": "synthetic cost units; not dollars",
        },
        "services": {
            "processing": {"shape": operation.shape, "base_mean_s": operation.mean},
            "handling": {"shape": handling.shape, "mean_s": handling.mean},
            "communication_latency": {
                "shape": condition.latency_shape,
                "mean_s": condition.latency_mean,
            },
            "parking_entry_exit": {"shape": 2, "mean_s": 1.0},
        },
        "nominal_transport_estimate": asdict(transport),
        "centralized_reassignment_improvement_threshold_cost_units": config.switch_threshold,
        "centralized_replanning": asdict(config),
        "facility": facility_spec,
        "source_references": [
            {"item": "flow templates and external order construction", "path": "src/autonomy_at_scale/centralized_scenario.py", "symbol": "FLOWS; run.jobs"},
            {"item": "production/transport offered-load formulas", "path": "src/autonomy_at_scale/workload.py", "symbol": "offered_processing_load; offered_workload"},
            {"item": "operation and handling service distributions; economics; deadline allowance; nominal transport estimate", "path": "src/autonomy_at_scale/centralized_scenario.py", "symbol": "run"},
            {"item": "economic cap and integral", "path": "src/autonomy_at_scale/production_economics.py", "symbol": "Economics.cap; Economics.lateness_between"},
            {"item": "reassignment improvement threshold", "path": "src/autonomy_at_scale/centralized.py", "symbol": "Configuration.switch_threshold"},
            {"item": "six-terminal facility, crossing/passage/buffer geometry and capacities", "path": "src/autonomy_at_scale/facility.py", "symbol": "PhysicalParameters; build_facility"},
            {"item": "robot protective geometry", "path": "src/autonomy_at_scale/centralized_scenario.py", "symbol": "run; Control.from_facility"},
            {"item": "initial WIP and production resource exclusivity", "path": "src/autonomy_at_scale/production.py", "symbol": "Production._stations; Production.eligible"},
        ],
    }
    source_values = {
        "flow templates and external order construction": spec["external_flow_templates"],
        "production/transport offered-load formulas": spec["offered_processing_loads"],
        "operation and handling service distributions; economics; deadline allowance; nominal transport estimate": {
            "services": spec["services"],
            "economics": spec["economics"],
            "nominal_transport_estimate": spec["nominal_transport_estimate"],
        },
        "economic cap and integral": spec["economics"],
        "reassignment improvement threshold": (
            spec["centralized_reassignment_improvement_threshold_cost_units"]
        ),
        "six-terminal facility, crossing/passage/buffer geometry and capacities": spec["facility"],
        "robot protective geometry": spec["facility"]["physical"],
        "initial WIP and production resource exclusivity": {
            "initial_wip": spec["initial_wip"],
            "processing_resource_model": spec["processing_resource_model"],
            "production_station_count": spec["production_station_count"],
            "processing_resource_capacity_per_station": (
                spec["processing_resource_capacity_per_station"]
            ),
        },
    }
    return spec, [
        {
            "item": ref["item"],
            "value": json.dumps(source_values[ref["item"]], sort_keys=True),
            "source_path": ref["path"],
            "source_symbol_or_field": ref["symbol"],
        }
        for ref in spec["source_references"]
    ]


def _availability() -> list[dict[str, str]]:
    return [
        {"metric": "Architecture, replication, seed, effective conditions, run identity", "status": "direct", "artifact": "status.json; metadata.json; central-summary.json", "limitation": "Validated against immutable manifests and run identity hash."},
        {"metric": "Holding, lateness, motion, total cost", "status": "direct and independently reconstructed", "artifact": "status.json; production.parquet; trajectories.parquet", "limitation": "Synthetic cost units; impulses are zero in this campaign."},
        {"metric": "Order release, completion, deadlines, unfinished cost", "status": "direct", "artifact": "production.parquet", "limitation": "Unfinished orders accrue holding and lateness through the horizon and remain included."},
        {"metric": "Rush designation", "status": "reconstructed", "artifact": "production.parquet; status.json", "limitation": "External job ordinal keyed through experiment.order.rush; initial orders are ordinary."},
        {"metric": "WIP, transport backlog, time averages", "status": "reconstructed exactly", "artifact": "production.parquet", "limitation": "Right-continuous event boundaries over [0,T]."},
        {"metric": "Station processing and ready queue occupancy", "status": "reconstructed exactly", "artifact": "production.parquet", "limitation": "Nonprocessing time is not classified as starvation."},
        {"metric": "Robot distance and loaded/unloaded moving time", "status": "direct and reconstructed", "artifact": "status.json; trajectories.parquet; production.parquet", "limitation": "Loaded motion is intersected with pickup-complete to dropoff-complete lifecycle."},
        {"metric": "Pedestrian waiting total and temporal intervals", "status": "reconstructed and reconciled", "artifact": "execution.parquet; status.json", "limitation": "Counts only intervals explicitly attributed to pedestrian stops."},
        {"metric": "Resource-blocked robot time total", "status": "direct", "artifact": "status.json result.fleet.blocked_seconds", "limitation": "Can overlap with pedestrian waits and other operational states."},
        {"metric": "Resource-blocked time trajectory", "status": "reconstructed only when reconciled", "artifact": "execution.parquet; status.json", "limitation": "Denied/admitted transition reconstruction is checked per robot against the authoritative total."},
        {"metric": "Persistent-cycle detections and detection snapshots", "status": "direct", "artifact": "execution.parquet", "limitation": "No stable cycle episode identifier or complete resolution history; detection is not proof of irrecoverable deadlock."},
        {"metric": "Cycle onset/detection age", "status": "available when present in snapshot", "artifact": "execution.parquet reason JSON", "limitation": "Resolution time and completed cycle duration are unavailable."},
        {"metric": "Physical protective-separation episodes", "status": "direct", "artifact": "contact_episodes.parquet", "limitation": "Reports recorded minimum/required separation; no causal attribution."},
        {"metric": "Logical parking membership", "status": "direct and reconstructed", "artifact": "buffer_events.parquet; metadata.json", "limitation": "Dwell is reconstructed from membership events and initial configuration."},
        {"metric": "Optimization counts/computation time", "status": "direct", "artifact": "status.json result.optimizer", "limitation": "Host computation time is separate from simulated time."},
        {"metric": "Communication message counts and delivery delay", "status": "direct and reconstructed", "artifact": "communication.parquet", "limitation": "available-generated is delivery delay, not information age at a decision."},
        {"metric": "Information age at decision", "status": "unavailable", "artifact": "communication.parquet", "limitation": "No decision-time observation-age field is recorded."},
        {"metric": "Primary-corridor versus bypass usage", "status": "unavailable from recorded contract", "artifact": "trajectories.parquet; facility.json", "limitation": "Trajectory segments do not retain route-edge identity; geometric classification would be an unapproved proxy."},
        {"metric": "Per-order motion cost", "status": "unavailable", "artifact": "trajectories.parquet", "limitation": "No approved rule attributes shared/unloaded motion expenditure to an individual order."},
        {"metric": "Exhaustive mutually exclusive robot idle/block/wait/parking partition", "status": "unavailable", "artifact": "execution.parquet; trajectories.parquet; buffer_events.parquet", "limitation": "Operational categories can overlap and are not an exhaustive partition."},
    ]


def _campaign_provenance(campaign_root: Path, provenance: dict[str, Any]) -> dict[str, Any]:
    revision = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True
    ).strip()
    return {
        **provenance,
        "analysis_revision_at_extraction": revision,
        "analysis_worktree_at_extraction": subprocess.check_output(
            ["git", "-C", str(ROOT), "status", "--short"], text=True
        ).strip(),
        "analysis_script_sha256": _sha256(Path(__file__)),
        "dependency_lock_file_verified": "uv.lock",
        "campaign_dependency_lock_sha256": DEPENDENCY_SHA256,
        "submitted_image_sha256": IMAGE_SHA256,
        "analysis_container_image_id": os.environ.get(
            "P4_ANALYSIS_IMAGE_ID", "not supplied by host"
        ),
        "campaign_root": campaign_root.relative_to(ROOT).as_posix(),
        "campaign_record_sha256": _sha256(campaign_root / "campaign-record.md"),
        "artifact_audit_sha256": _sha256(campaign_root / "artifact-audit.md"),
        "campaign_manifest_sha256_verified": provenance["campaign_manifest_sha256"],
    }


def _write_batch(staging: Path, batch: dict[str, Any]) -> None:
    _write_json(staging / "batch.json", batch)


def _serialize_analysis_extra(extra: dict[str, Any]) -> dict[str, Any]:
    serialized = dict(extra)
    exogenous = dict(extra["exogenous"])
    exogenous["service_samples"] = [
        {"key": list(key), "value": value}
        for key, value in exogenous["service_samples"].items()
    ]
    serialized["exogenous"] = exogenous
    return serialized


def _deserialize_analysis_extra(extra: dict[str, Any]) -> dict[str, Any]:
    restored = dict(extra)
    exogenous = dict(extra["exogenous"])
    exogenous["service_samples"] = {
        tuple(row["key"]): row["value"] for row in exogenous["service_samples"]
    }
    restored["exogenous"] = exogenous
    return restored


def _read_run_checkpoint(path: Path, record: dict[str, Any]) -> tuple[Any, ...]:
    checkpoint = _read_json(path)
    expected_hash = hashlib.sha256(canonical(record).encode()).hexdigest()
    if checkpoint.get("run_id") != record["run_id"] or checkpoint.get("record_sha256") != expected_hash:
        raise ValueError(f"derived checkpoint does not match campaign run: {path.name}")
    extra = _deserialize_analysis_extra(checkpoint["extra"])
    return (
        checkpoint["metric"],
        checkpoint["temporal"],
        checkpoint["episodes"],
        extra,
    )


def _paired_fixture() -> dict[str, Any]:
    c, d = [100.0, 90.0, 110.0], [120.0, 80.0, 140.0]
    differences = [right - left for left, right in zip(c, d, strict=True)]
    stats = summarize(differences)
    return {
        "centralized_costs": c,
        "decentralized_costs": d,
        "differences": differences,
        "mean": stats["mean"],
        "sd": stats["sd"],
        "se": stats["se"],
    }


def _interaction_fixture() -> dict[str, float]:
    reference = 110.0 - 100.0
    treatment = 180.0 - 150.0
    return {
        "reference_difference": reference,
        "treatment_difference": treatment,
        "interaction": treatment - reference,
    }


def _time_fixture() -> dict[str, float]:
    events = [(0.0, 2), (10.0, 3), (20.0, -4)]
    count, area = integrate_events(events, 30.0)
    cumulative = _cumulative(_bins_for_intervals([(0.0, 60.0)], 120, 60))
    return {
        "terminal_count": count,
        "integral": area,
        "average": area / 30,
        "interval_cumulative_at_0": cumulative[0],
        "interval_cumulative_at_60": cumulative[1],
        "interval_cumulative_at_120": cumulative[2],
    }


def _figure(
    output: Path, name: str, figure: plt.Figure, data_rows: list[dict[str, Any]]
) -> None:
    figure.tight_layout()
    figure.savefig(output / f"{name}.png", dpi=160)
    figure.savefig(output / f"{name}.pdf")
    plt.close(figure)
    for row in data_rows:
        if "figure" not in row:
            row["figure"] = name


def _draw_figures(
    output: Path,
    metrics: list[dict[str, Any]],
    pairs: list[dict[str, Any]],
    pair_summary: list[dict[str, Any]],
    interactions: list[dict[str, Any]],
    interaction_summaries: list[dict[str, Any]],
    temporal_summaries: list[dict[str, Any]],
    temporal_differences: list[dict[str, Any]],
    class_rows: list[dict[str, Any]],
    condition_summaries: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    figure_data: list[dict[str, Any]] = []
    data: dict[tuple[Any, ...], dict[str, Any]] = {
        (
            row["experiment"], row.get("arrival_multiplier"), row.get("pedestrian"),
            row.get("operation_mean_multiplier"), row.get("rush_fraction"), row["metric"],
        ): row
        for row in pair_summary
    }
    exp1 = plt.figure(figsize=(8, 4.5))
    ax = exp1.add_subplot(111)
    for pedestrian, marker in (("nominal", "o"), ("no-trips", "^")):
        values = [
            data[("experiment1", alpha, pedestrian, 1.0, 0.0, "difference_total")]
            for alpha in (0.5, 1.0, 1.5, 2.0)
        ]
        ax.errorbar(
            [0.5, 1.0, 1.5, 2.0],
            [row["mean"] for row in values],
            yerr=[row["se"] for row in values],
            marker=marker,
            capsize=3,
            label=pedestrian,
        )
        figure_data.extend(
            {
                "series": pedestrian,
                "x": alpha,
                "metric": "D_minus_C_total_cost",
                "mean": row["mean"],
                "se": row["se"],
                "n": row["n"],
            }
            for alpha, row in zip((0.5, 1.0, 1.5, 2.0), values, strict=True)
        )
    ax.axhline(0, color="#666666", linewidth=1)
    ax.set(xlabel="Arrival multiplier", ylabel="Mean paired D − C cost (synthetic units)", title="Experiment 1 architectural cost differences")
    ax.legend()
    _figure(output, "exp1-paired-cost", exp1, figure_data)

    exp1_interaction = [
        row
        for row in interaction_summaries
        if row["experiment"] == "experiment1" and row["metric"] == "interaction_total"
    ]
    exp1_interaction.sort(key=lambda row: row["arrival_multiplier"])
    fig, ax = plt.subplots(figsize=(7, 4))
    ax.errorbar(
        [row["arrival_multiplier"] for row in exp1_interaction],
        [row["mean"] for row in exp1_interaction],
        yerr=[row["se"] for row in exp1_interaction],
        marker="o",
        capsize=3,
    )
    ax.axhline(0, color="#666666", linewidth=1)
    ax.set(xlabel="Arrival multiplier", ylabel="Mean interaction (synthetic cost units)", title="Experiment 1 pedestrian interaction: d(nominal) − d(no-trips)")
    figure_data.extend(
        [
            {
                "series": "nominal-minus-no-trips",
                "x": row["arrival_multiplier"],
                "metric": "interaction_total",
                "mean": row["mean"],
                "se": row["se"],
                "n": row["n"],
            }
            for row in exp1_interaction
        ]
    )
    _figure(output, "exp1-pedestrian-interaction", fig, figure_data)

    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5), sharex=True)
    line_colors = {0.5: "#440154", 1.0: "#31688e", 1.5: "#35b779", 2.0: "#fde725"}
    for ax, metric, ylabel in (
        (axes[0], "nominal_minus_no_trips_production_wip", "WIP difference (orders)"),
        (axes[1], "nominal_minus_no_trips_transport_backlog", "Backlog difference (requests)"),
    ):
        for architecture in ARCHITECTURES:
            for alpha in (0.5, 1.0, 1.5, 2.0):
                group = [
                    row
                    for row in temporal_differences
                    if row["architecture"] == architecture
                    and row["arrival_multiplier"] == alpha
                    and row["metric"] == metric
                ]
                group.sort(key=lambda row: row["time_s"])
                style = "-" if architecture == "centralized" else "--"
                ax.plot(
                    [row["time_s"] / 3600 for row in group],
                    [row["mean"] for row in group],
                    color=line_colors[alpha],
                    linestyle=style,
                    label=f"α={alpha:g}, {architecture[0].upper()}",
                )
                figure_data.extend(
                    {
                        "series": f"alpha={alpha:g};architecture={architecture}",
                        "x": row["time_s"],
                        "metric": metric,
                        "mean": row["mean"],
                        "se": row["se"],
                        "n": row["n"],
                    }
                    for row in group
                )
        for start, end, phase in DEFAULT_TIMETABLE:
            if phase in (Regime.COFFEE_OUT, Regime.LUNCH_OUT, Regime.RETURN):
                ax.axvspan(start / 3600, end / 3600, color="#eab464", alpha=0.16)
        ax.axhline(0, color="#666666", linewidth=0.8)
        ax.set(xlabel="Simulation hours", ylabel=ylabel)
        ax.legend(fontsize=7, ncol=2)
    fig.suptitle("Experiment 1 nominal − no-trips temporal differences; mean across replications")
    _figure(output, "exp1-phase-aligned-temporal", fig, figure_data)

    fig, axes = plt.subplots(1, 2, figsize=(11, 4.5))
    for ax, metric, ylabel in (
        (axes[0], "pedestrian_wait_robot_s", "Pedestrian-induced waiting (robot-s)"),
        (axes[1], "resource_blocked_robot_s", "Arbiter-reported blocked time (robot-s)"),
    ):
        for architecture in ARCHITECTURES:
            for pedestrian, style in (("nominal", "-"), ("no-trips", "--")):
                group = [
                    row
                    for row in condition_summaries
                    if row["experiment"] == "experiment1"
                    and row["architecture"] == architecture
                    and row["pedestrian"] == pedestrian
                    and row["metric"] == metric
                ]
                group.sort(key=lambda row: row["arrival_multiplier"])
                ax.errorbar(
                    [row["arrival_multiplier"] for row in group],
                    [row["mean"] for row in group],
                    yerr=[row["se"] for row in group],
                    marker="o" if architecture == "centralized" else "^",
                    linestyle=style,
                    color=COLORS[architecture],
                    capsize=2,
                    label=f"{architecture[0].upper()}, {pedestrian}",
                )
                figure_data.extend(
                    {
                        "series": f"{architecture};{pedestrian}",
                        "x": row["arrival_multiplier"],
                        "metric": metric,
                        "mean": row["mean"],
                        "se": row["se"],
                        "n": row["n"],
                    }
                    for row in group
                )
        ax.set(xlabel="Arrival multiplier", ylabel=ylabel)
        ax.legend(fontsize=7)
    fig.suptitle("Direct pedestrian waiting and resource-blocked robot time (mean ± SE)")
    _figure(output, "exp1-waiting-vs-blockage", fig, figure_data)

    exp2 = plt.figure(figsize=(7, 4.5))
    ax = exp2.add_subplot(111)
    for rush, marker in ((0.0, "o"), (0.1, "^")):
        rows = [
            data[("experiment2", 1.0, "nominal", multiplier, rush, "difference_total")]
            for multiplier in (26.785714285714285, 53.57142857142857, 75.89285714285714)
        ]
        loads = (0.30, 0.60, 0.85)
        ax.errorbar(
            loads,
            [row["mean"] for row in rows],
            yerr=[row["se"] for row in rows],
            marker=marker,
            capsize=3,
            label="rush treatment" if rush else "ordinary-only reference",
        )
        figure_data.extend(
            {
                "series": "rush" if rush else "ordinary-reference",
                "x": load,
                "metric": "D_minus_C_total_cost",
                "mean": row["mean"],
                "se": row["se"],
                "n": row["n"],
            }
            for load, row in zip(loads, rows, strict=True)
        )
    ax.axhline(0, color="#666666", linewidth=1)
    ax.set(xlabel="Nominal offered station load", ylabel="Mean paired D − C cost (synthetic units)", title="Experiment 2 architectural cost differences")
    ax.legend()
    _figure(output, "exp2-paired-cost", exp2, figure_data)

    exp2_interaction = [
        row
        for row in interaction_summaries
        if row["experiment"] == "experiment2" and row["metric"] == "interaction_total"
    ]
    exp2_interaction.sort(key=lambda row: row["offered_load"])
    fig, ax = plt.subplots(figsize=(7, 4))
    ax.errorbar(
        [row["offered_load"] for row in exp2_interaction],
        [row["mean"] for row in exp2_interaction],
        yerr=[row["se"] for row in exp2_interaction],
        marker="o",
        capsize=3,
    )
    ax.axhline(0, color="#666666", linewidth=1)
    ax.set(xlabel="Nominal offered station load", ylabel="Mean interaction (synthetic cost units)", title="Experiment 2 urgency interaction: d(rush) − d(reference)")
    figure_data.extend(
        [
            {
                "series": "rush-minus-reference",
                "x": row["offered_load"],
                "metric": "interaction_total",
                "mean": row["mean"],
                "se": row["se"],
                "n": row["n"],
            }
            for row in exp2_interaction
        ]
    )
    _figure(output, "exp2-urgency-interaction", fig, figure_data)

    fig, axes = plt.subplots(1, 2, figsize=(11, 4.5))
    for order_class, marker in (("ordinary", "o"), ("rush", "^")):
        selected = [
            row
            for row in class_rows
            if row["experiment"] == "experiment2" and row["order_class"] == order_class
        ]
        grouped = _group(
            selected,
            (
                "architecture",
                "operation_mean_multiplier",
                "rush_fraction",
                "rush_compression",
            ),
        )
        for (architecture, multiplier, rush_fraction, rush_compression), members in grouped.items():
            available = [row for row in members if row["class_available"]]
            if not available:
                continue
            load = {26.785714285714285: 0.30, 53.57142857142857: 0.60, 75.89285714285714: 0.85}[multiplier]
            condition_label = (
                "ordinary-only reference"
                if rush_fraction == 0
                else f"rush treatment ({rush_fraction:g}, {rush_compression:g})"
            )
            x = load + (-0.012 if rush_fraction == 0 else 0.012)
            fraction = mean(row["completion_fraction"] for row in available)
            cost = mean(
                row["holding_cost_per_released_order"] + row["lateness_cost_per_released_order"]
                for row in available
            )
            series = f"{architecture};{order_class};{condition_label}"
            axes[0].scatter(x, fraction, marker=marker, color=COLORS[architecture], label=series)
            axes[1].scatter(x, cost, marker=marker, color=COLORS[architecture], label=series)
            for ax, metric, value in (
                (axes[0], "completion_fraction", fraction),
                (axes[1], "holding_plus_lateness_per_released_order", cost),
            ):
                figure_data.append(
                    {
                        "series": series,
                        "x": x,
                        "metric": metric,
                        "mean": value,
                        "se": None,
                        "n": len(available),
                        "rush_fraction": rush_fraction,
                        "rush_compression": rush_compression,
                    }
                )
    axes[0].set(xlabel="Nominal offered station load", ylabel="Completed / released", ylim=(0, 1.05))
    axes[1].set(xlabel="Nominal offered station load", ylabel="Holding + lateness per released order (synthetic units)")
    axes[0].legend(fontsize=7)
    axes[1].legend(fontsize=7)
    fig.suptitle("Experiment 2 urgency classes; means across runs, class unavailable when absent")
    _figure(output, "exp2-urgency-class-outcomes", fig, figure_data)

    fig, axes = plt.subplots(2, 3, figsize=(14, 7), squeeze=False)
    for row_index, experiment in enumerate(("experiment1", "experiment2")):
        for column, component in enumerate(COMPONENTS):
            ax = axes[row_index][column]
            metric = f"difference_{component}"
            selected = [row for row in pair_summary if row["experiment"] == experiment and row["metric"] == metric]
            grouping_factor = "arrival_multiplier" if experiment == "experiment1" else "operation_mean_multiplier"
            conditions = sorted({row[grouping_factor] for row in selected})
            for pedestrian_or_rush in (
                (("nominal", "no-trips") if experiment == "experiment1" else (0.0, 0.1))
            ):
                subset = [
                    row
                    for row in selected
                    if (
                        row["pedestrian"] == pedestrian_or_rush
                        if experiment == "experiment1"
                        else row["rush_fraction"] == pedestrian_or_rush
                    )
                ]
                subset.sort(key=lambda row: row[grouping_factor])
                x = (
                    [row["arrival_multiplier"] for row in subset]
                    if experiment == "experiment1"
                    else [{26.785714285714285: 0.30, 53.57142857142857: 0.60, 75.89285714285714: 0.85}[row["operation_mean_multiplier"]] for row in subset]
                )
                label = pedestrian_or_rush if isinstance(pedestrian_or_rush, str) else ("rush" if pedestrian_or_rush else "ordinary-only")
                ax.errorbar(x, [row["mean"] for row in subset], yerr=[row["se"] for row in subset], marker="o", capsize=2, label=label)
                figure_data.extend(
                    {
                        "series": f"{experiment};{label}",
                        "x": px,
                        "metric": metric,
                        "mean": item["mean"],
                        "se": item["se"],
                        "n": item["n"],
                    }
                    for px, item in zip(x, subset, strict=True)
                )
            ax.axhline(0, color="#666666", linewidth=0.8)
            ax.set(
                xlabel="Arrival multiplier" if experiment == "experiment1" else "Nominal offered station load",
                ylabel=f"Mean D − C {component} cost",
                title=experiment.replace("experiment", "Experiment "),
            )
            ax.legend(fontsize=7)
    fig.suptitle("Paired economic component differences (synthetic cost units)")
    _figure(output, "economic-component-decomposition", fig, figure_data)

    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5))
    incidence_data = []
    for ax, experiment in zip(axes, ("experiment1", "experiment2"), strict=True):
        selected = [row for row in metrics if row["experiment"] == experiment]
        factor = "arrival_multiplier" if experiment == "experiment1" else "operation_mean_multiplier"
        labels = sorted({row[factor] for row in selected})
        offsets = {"centralized": -0.07, "decentralized": 0.07}
        for architecture in ARCHITECTURES:
            for treatment in (
                ("nominal", "no-trips") if experiment == "experiment1" else (0.0, 0.1)
            ):
                group = [
                    row
                    for row in selected
                    if row["architecture"] == architecture
                    and (
                        row["pedestrian"] == treatment
                        if experiment == "experiment1"
                        else row["rush_fraction"] == treatment
                    )
                ]
                for x_index, value in enumerate(labels):
                    cell = [row for row in group if row[factor] == value]
                    if not cell:
                        continue
                    incidence = sum(row["persistent_cycle_detections"] > 0 for row in cell) / len(cell)
                    blocked = mean(row["resource_blocked_robot_s"] for row in cell)
                    x = (value if experiment == "experiment1" else {26.785714285714285: 0.30, 53.57142857142857: 0.60, 75.89285714285714: 0.85}[value]) + offsets[architecture]
                    ax.scatter(x, incidence, marker="o" if architecture == "centralized" else "^", color=COLORS[architecture], s=40 + blocked / 250, alpha=0.75)
                    incidence_data.append(
                        {
                            "series": f"{architecture};{treatment}",
                            "x": x,
                            "metric": "fraction_runs_with_persistent_cycle_detection",
                            "mean": incidence,
                            "se": None,
                            "n": len(cell),
                            "resource_blocked_robot_s_mean": blocked,
                            "persistent_cycle_detection_runs": sum(row["persistent_cycle_detections"] > 0 for row in cell),
                        }
                    )
        ax.set(
            xlabel="Arrival multiplier" if experiment == "experiment1" else "Nominal offered station load",
            ylabel="Fraction of runs with persistent-cycle detections",
            ylim=(-0.05, 1.05),
            title=experiment.replace("experiment", "Experiment "),
        )
    fig.suptitle("Persistent-cycle detection incidence; marker area increases with mean blocked robot-seconds")
    figure_data.extend(incidence_data)
    _figure(output, "cycle-blockage-incidence", fig, figure_data)
    return figure_data


def execute(campaign_root: Path, output: Path) -> dict[str, Any]:
    started = perf_counter()
    cpu_start = os.times()
    if output.exists():
        raise FileExistsError(f"analysis output already exists; refusing to overwrite: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = output.with_name(output.name + ".partial")
    staging.mkdir(parents=True, exist_ok=True)
    checkpoint_dir = staging / "per-realization"
    checkpoint_dir.mkdir(exist_ok=True)
    current_stage = "synthetic_preflight"
    try:
        factorial_fixture = _synthetic_factorial_cardinalities()
        _write_json_atomic(
            staging / "analysis-status.json",
            {
                "status": "in_progress",
                "stage": current_stage,
                "factorial_fixture": factorial_fixture,
            },
        )
        current_stage = "campaign_preflight"
        batch_path = staging / "batch.json"
        provenance_path = staging / "provenance-record.json"
        if batch_path.is_file() and provenance_path.is_file():
            batch = _read_json(batch_path)
            provenance_record = _read_json(provenance_path)
            for name, expected_sha in MANIFEST_SHA256.items():
                if _sha256(campaign_root / name) != expected_sha:
                    raise ValueError(f"campaign manifest checksum changed: {name}")
            if _sha256(ROOT / "outputs/p3.2-catalogue.npz") != CATALOGUE_SHA256:
                raise ValueError("route catalogue checksum changed since checkpointing")
            if _sha256(ROOT / "uv.lock") != DEPENDENCY_SHA256:
                raise ValueError("dependency lock checksum changed since checkpointing")
            if (
                _sha256(campaign_root / "campaign-record.md")
                != provenance_record.get("campaign_record_sha256")
                or _sha256(campaign_root / "artifact-audit.md")
                != provenance_record.get("artifact_audit_sha256")
            ):
                raise ValueError("campaign records changed since checkpointing")
        else:
            batch, provenance_record = build_batch(campaign_root)
            _write_json_atomic(batch_path, batch)
            _write_json_atomic(provenance_path, provenance_record)
        _write_json_atomic(
            staging / "analysis-status.json",
            {
                "status": "in_progress",
                "stage": current_stage,
                "factorial_fixture": factorial_fixture,
                "campaign_runs": len(batch["runs"]),
                "derived_runs_recovered": len(list(checkpoint_dir.glob("*.json"))),
            },
        )
        raw_pairing = pairing(batch)
        if len(raw_pairing) != 168 or not all(row["exact"] for row in raw_pairing):
            raise ValueError("existing architectural pairing verifier did not validate all 168 pairs")
        records = batch["runs"]
        metrics = []
        temporal = []
        episodes = []
        class_rows = []
        auxiliary: dict[str, dict[str, Any]] = {}
        max_class_residual = 0.0
        current_stage = "per_realization_extraction"
        for record in records:
            checkpoint_path = checkpoint_dir / f"{record['run_id']}.json"
            if checkpoint_path.exists():
                metric, series, run_episodes, extra = _read_run_checkpoint(
                    checkpoint_path, record
                )
            else:
                metric, series, run_episodes, extra = analyze_run(record)
                _write_json_atomic(
                    checkpoint_path,
                    {
                        "run_id": record["run_id"],
                        "record_sha256": hashlib.sha256(
                            canonical(record).encode()
                        ).hexdigest(),
                        "metric": metric,
                        "temporal": series,
                        "episodes": run_episodes,
                        "extra": _serialize_analysis_extra(extra),
                    },
                )
            metrics.append(metric)
            temporal.extend(series)
            episodes.extend(
                {"run_id": record["run_id"], **row}
                if "run_id" not in row
                else row
                for row in run_episodes
            )
            class_rows.extend(extra["order_classes"])
            auxiliary[record["run_id"]] = extra
            max_class_residual = max(
                max_class_residual, extra["availability"].get("class_cost_residual", 0.0)
            )
            _write_json_atomic(
                staging / "analysis-status.json",
                {
                    "status": "in_progress",
                    "stage": current_stage,
                    "factorial_fixture": factorial_fixture,
                    "campaign_runs": len(records),
                    "derived_runs_recovered_or_completed": len(metrics),
                },
            )
        if len(metrics) != 336:
            raise ValueError("not all production runs were analyzed")
        _write_csv(staging / "run-metrics.csv", metrics)
        _write_parquet(staging / "run-metrics.parquet", metrics)
        _write_parquet(staging / "temporal-trajectories.parquet", temporal)
        _write_csv(staging / "urgency-class-metrics.csv", class_rows)
        _write_csv(staging / "operational-episodes.csv", episodes)
        _write_csv(
            staging / "persistent-cycle-detections.csv",
            [row for row in episodes if row.get("episode_type") == "persistent_cycle_detection"],
        )
        current_stage = "matching_and_aggregation"
        treatment_pairs = verify_treatment_pairing(records, auxiliary)
        pairs, pair_summaries, combined_interactions = build_pairs(records, metrics)
        interactions = [row for row in combined_interactions if "interaction_total" in row]
        interaction_summaries = [row for row in combined_interactions if "metric" in row]
        if (
            len(pairs) != 168
            or len(pair_summaries) != 56
            or len(interactions) != 84
            or len(interaction_summaries) != 28
        ):
            raise ValueError("paired or interaction table cardinality is incorrect")
        expected_pair_groups = Counter(
            (row["experiment"], row["arrival_multiplier"], row["pedestrian"],
             row["operation_mean_multiplier"], row["rush_fraction"])
            for row in pairs
        )
        if any(value != 12 for value in expected_pair_groups.values()):
            raise ValueError("a condition-specific paired estimate does not have 12 replications")
        expected_interactions = Counter(
            (row["experiment"], row["arrival_multiplier"], row["offered_load"])
            for row in interactions
        )
        if any(value != 12 for value in expected_interactions.values()):
            raise ValueError("an interaction contrast does not have 12 replications")
        _write_csv(staging / "architectural-pairs.csv", pairs)
        _write_csv(staging / "paired-condition-summaries.csv", pair_summaries)
        _write_csv(staging / "interaction-contrasts.csv", interactions)
        _write_csv(staging / "interaction-summaries.csv", interaction_summaries)
        _write_csv(staging / "architecture-exogenous-pairing.csv", treatment_pairs)
        _write_json_atomic(
            staging / "analysis-status.json",
            {
                "status": "in_progress",
                "stage": current_stage,
                "factorial_fixture": factorial_fixture,
                "verified_campaign_runs": len(metrics),
                "architectural_pairs": len(pairs),
                "condition_metric_summaries": len(pair_summaries),
                "interactions": len(interactions),
                "interaction_metric_summaries": len(interaction_summaries),
            },
        )

        current_stage = "secondary_aggregation"
        condition_summaries = _condition_summaries(metrics)
        temporal_summary = _temporal_summaries(
            temporal,
            (
                "experiment", "architecture", "arrival_multiplier", "pedestrian",
                "operation_mean_multiplier", "rush_fraction",
            ),
        )
        temporal_differences, temporal_difference_summary = _temporal_differences(temporal)
        phase_windows, phase_summaries = _phase_windows(temporal, GRID_SECONDS)
        spec, source_spec_rows = _specification(ROOT / "outputs/p3.2-catalogue.npz")
        availability = _availability()

        shutil.copyfile(
            ROOT / "analysis/P4_PRODUCTION_ANALYSIS.md",
            staging / "README.md",
        )
        _write_csv(staging / "run-metrics.csv", metrics)
        _write_parquet(staging / "run-metrics.parquet", metrics)
        _write_csv(staging / "architectural-pairs.csv", pairs)
        _write_csv(staging / "paired-condition-summaries.csv", pair_summaries)
        _write_csv(staging / "interaction-contrasts.csv", interactions)
        _write_csv(staging / "interaction-summaries.csv", interaction_summaries)
        _write_csv(staging / "condition-summaries.csv", condition_summaries)
        _write_parquet(staging / "temporal-trajectories.parquet", temporal)
        _write_parquet(staging / "temporal-condition-summaries.parquet", temporal_summary)
        _write_parquet(staging / "temporal-interaction-differences.parquet", temporal_differences)
        _write_parquet(staging / "temporal-interaction-summaries.parquet", temporal_difference_summary)
        _write_csv(staging / "phase-windows.csv", phase_windows)
        _write_csv(staging / "phase-window-difference-summaries.csv", phase_summaries)
        _write_csv(staging / "urgency-class-metrics.csv", class_rows)
        _write_csv(staging / "operational-episodes.csv", episodes)
        _write_csv(
            staging / "persistent-cycle-detections.csv",
            [row for row in episodes if row.get("episode_type") == "persistent_cycle_detection"],
        )
        _write_csv(staging / "architecture-exogenous-pairing.csv", treatment_pairs)
        _write_json(staging / "architecture-pairing-verification.json", raw_pairing)
        _write_json(staging / "scientific-specification.json", spec)
        _write_csv(staging / "scientific-specification.csv", source_spec_rows)
        _write_csv(staging / "measurement-availability.csv", availability)
        _write_json(staging / "campaign-provenance.json", _campaign_provenance(campaign_root, provenance_record))

        current_stage = "optional_figures"
        figure_status = {"status": "passed"}
        try:
            figure_data = _draw_figures(
                staging,
                metrics,
                pairs,
                pair_summaries,
                interactions,
                interaction_summaries,
                temporal_summary,
                temporal_difference_summary,
                class_rows,
                condition_summaries,
            )
        except Exception as error:
            figure_data = []
            figure_status = {
                "status": "failed",
                "error_type": type(error).__name__,
                "error": str(error),
                "partial_figure_files": sorted(
                    path.name
                    for path in staging.iterdir()
                    if path.suffix in (".png", ".pdf")
                ),
            }
        _write_json(staging / "figure-generation-status.json", figure_status)
        _write_csv(staging / "preliminary-figure-data.csv", figure_data)

        max_cost_residual = max(row["cost_reconstruction_residual"] for row in metrics)
        max_balance_residual = max(
            max(abs(row["production_conservation_residual"]), abs(row["transport_conservation_residual"]))
            for row in metrics
        )
        max_component_residual = max(
            abs(row["component_difference_sum_residual"]) for row in pairs
        )
        max_interaction_residual = max(
            abs(row["component_interaction_sum_residual"]) for row in interactions
        )
        max_impulse_cost = max(abs(row["impulses"]) for row in metrics)
        blocked_available_n = sum(row["resource_block_temporal_available"] for row in metrics)
        pedestrian_available_n = sum(row["pedestrian_wait_temporal_available"] for row in metrics)
        fixture = {
            "paired_estimator": _paired_fixture(),
            "interaction": _interaction_fixture(),
            "production_conservation": {
                "initial": 3,
                "external_arrivals": 5,
                "completions": 4,
                "terminal": conservation(3, 5, 4),
            },
            "time_integration": _time_fixture(),
        }
        verification = {
            "status": "PASS",
            "campaign_runs": len(metrics),
            "experiment1_runs": sum(row["experiment"] == "experiment1" for row in metrics),
            "experiment2_runs": sum(row["experiment"] == "experiment2" for row in metrics),
            "unique_run_ids": len({row["run_id"] for row in metrics}),
            "unique_specifications": len({canonical(row["spec"]) for row in records}),
            "smoke_runs_excluded": len(batch["excluded_smoke_specs"]),
            "architectural_pairs": len(pairs),
            "existing_pairing_checks_passed": len(raw_pairing),
            "pedestrian_interaction_contrasts": sum(row["experiment"] == "experiment1" for row in interactions),
            "urgency_interaction_contrasts": sum(row["experiment"] == "experiment2" for row in interactions),
            "treatment_pair_exogenous_checks": len(treatment_pairs),
            "all_exogenous_pair_checks_passed": all(row["passed"] for row in treatment_pairs),
            "all_runs_at_full_horizon_s": min(row["horizon_s"] for row in metrics) == HORIZON == max(row["horizon_s"] for row in metrics),
            "all_production_and_transport_balances_passed": max_balance_residual == 0,
            "maximum_balance_residual_orders_or_requests": max_balance_residual,
            "maximum_independent_cost_reconstruction_residual_synthetic_units": max_cost_residual,
            "maximum_component_pair_sum_residual_synthetic_units": max_component_residual,
            "maximum_component_interaction_sum_residual_synthetic_units": max_interaction_residual,
            "maximum_absolute_impulse_cost_synthetic_units": max_impulse_cost,
            "all_impulse_costs_zero": max_impulse_cost == 0,
            "figure_generation": figure_status,
            "maximum_urgency_class_cost_residual_synthetic_units": max_class_residual,
            "resource_block_temporal_reconstructed_runs": blocked_available_n,
            "pedestrian_wait_temporal_reconstructed_runs": pedestrian_available_n,
            "cycle_detection_rows": sum(row["persistent_cycle_detection_rows"] for row in metrics),
            "runs_with_persistent_cycle_detections": sum(row["persistent_cycle_detections"] > 0 for row in metrics),
            "unfinished_orders_included": sum(row["unfinished_orders"] for row in metrics),
            "runs_with_terminal_wip": sum(row["terminal_wip"] > 0 for row in metrics),
            "runs_with_terminal_transport_backlog": sum(row["terminal_transport_backlog"] > 0 for row in metrics),
            "fixture_observations": fixture,
            "fixture_expected": {
                "paired_differences": [20.0, -10.0, 30.0],
                "paired_mean": 40 / 3,
                "paired_se_approx": 12.0185042515,
                "interaction": 20.0,
                "production_terminal": 4,
                "time_integral": 80.0,
                "time_average": 8 / 3,
                "interval_cumulative_at_0": 0.0,
                "interval_cumulative_at_60": 60.0,
                "interval_cumulative_at_120": 60.0,
            },
            "fixture_tolerances": {
                "paired_se_absolute": 1e-9,
                "interaction_absolute": 0.0,
                "conservation_absolute": 0.0,
                "time_integral_absolute": 0.0,
            },
        }
        if (
            verification["experiment1_runs"] != 192
            or verification["experiment2_runs"] != 144
            or verification["unique_run_ids"] != 336
            or verification["architectural_pairs"] != 168
            or verification["pedestrian_interaction_contrasts"] != 48
            or verification["urgency_interaction_contrasts"] != 36
            or max_cost_residual > METRIC_TOLERANCE
            or max_component_residual > METRIC_TOLERANCE
            or max_interaction_residual > METRIC_TOLERANCE
            or max_impulse_cost != 0
            or fixture["paired_estimator"]["differences"] != [20.0, -10.0, 30.0]
            or abs(fixture["paired_estimator"]["mean"] - 40 / 3) > 1e-12
            or abs(fixture["paired_estimator"]["se"] - 12.0185042515) > 1e-9
            or fixture["interaction"]["interaction"] != 20
            or fixture["production_conservation"]["terminal"] != 4
            or fixture["time_integration"]["integral"] != 80
            or fixture["time_integration"]["average"] != 8 / 3
            or fixture["time_integration"]["interval_cumulative_at_0"] != 0
            or fixture["time_integration"]["interval_cumulative_at_60"] != 60
            or fixture["time_integration"]["interval_cumulative_at_120"] != 60
        ):
            raise ValueError("one or more analytical acceptance criteria failed")
        _write_json(staging / "verification.json", verification)

        wall_s = perf_counter() - started
        cpu_end = os.times()
        analysis_run = {
            "command": "docker run --rm --platform linux/amd64 --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=128m -v \"$PWD:/audit:ro\" -v \"$PWD/outputs/p4-production:/out:rw\" -w /audit -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONPATH=/audit/src:/audit/analysis me570:p4-production /opt/venv/bin/python analysis/p4_production.py --campaign-root /audit/outputs/p4-production --output /out/analysis",
            "platform": platform.platform(),
            "python": platform.python_version(),
            "wall_seconds": wall_s,
            "cpu_seconds": (cpu_end.user - cpu_start.user) + (cpu_end.system - cpu_start.system),
            "peak_rss_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
            "analyzed_runs_per_second": len(metrics) / wall_s,
            "run_count": len(metrics),
            "run_level_rows": len(metrics),
            "temporal_rows": len(temporal),
            "peak_live_working_set_scope": "one run's telemetry plus bounded per-run derived rows",
        }
        _write_json(staging / "analysis-run.json", analysis_run)

        overview = {
            "acceptance": verification,
            "principal_paired_summaries": [
                row
                for row in pair_summaries
                if row["metric"] == "difference_total"
            ],
            "principal_interaction_summaries": [
                row for row in interaction_summaries if row["metric"] == "interaction_total"
            ],
            "operational_totals": {
                name: sum(row[name] for row in metrics)
                for name in (
                    "persistent_cycle_detections",
                    "unfinished_orders",
                    "terminal_transport_backlog",
                )
            },
            "output_files": sorted(
                path.name for path in staging.iterdir() if path.is_file()
            ),
        }
        _write_json(staging / "analysis-summary.json", overview)
        output_size = sum(path.stat().st_size for path in staging.rglob("*") if path.is_file())
        analysis_run["output_bytes"] = output_size
        _write_json(staging / "analysis-run.json", analysis_run)
        _write_json_atomic(
            staging / "analysis-status.json",
            {
                "status": "verified",
                "stage": "complete",
                "campaign_runs": len(metrics),
                "verification": "PASS",
            },
        )
        staging.rename(output)
        return overview
    except Exception as error:
        _write_json_atomic(
            staging / "analysis-status.json",
            {
                "status": "incomplete_unverified",
                "stage": current_stage,
                "error_type": type(error).__name__,
                "error": str(error),
                "campaign_runs": len(batch["runs"]) if "batch" in locals() else None,
                "derived_realizations": (
                    len(list(checkpoint_dir.glob("*.json"))) if checkpoint_dir.exists() else 0
                ),
            },
        )
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--campaign-root",
        type=Path,
        default=ROOT / "outputs/p4-production",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "outputs/p4-production/analysis",
    )
    args = parser.parse_args()
    campaign_root = args.campaign_root.resolve()
    output = args.output.resolve()
    result = execute(campaign_root, output)
    print(
        json.dumps(
            {
                "status": result["acceptance"]["status"],
                "runs": result["acceptance"]["campaign_runs"],
                "pairs": result["acceptance"]["architectural_pairs"],
                "interactions": (
                    result["acceptance"]["pedestrian_interaction_contrasts"]
                    + result["acceptance"]["urgency_interaction_contrasts"]
                ),
                "output": str(output),
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
