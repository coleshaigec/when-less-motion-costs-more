"""Reproducible fixed-architecture experiment batches and paired differences."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import platform
import traceback
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from math import isfinite, sqrt
from pathlib import Path
from statistics import mean, stdev
from time import perf_counter

from autonomy_at_scale.centralized_scenario import OperatingCondition, run
from autonomy_at_scale.random_streams import make_rng


@dataclass(frozen=True, slots=True)
class RunSpec:
    architecture: str
    condition: OperatingCondition
    replication: int
    horizon: float = 28800
    root_seed: int = 570

    def __post_init__(self) -> None:
        if self.architecture not in ("centralized", "decentralized"):
            raise ValueError("unknown architecture")
        if not isfinite(self.horizon) or not 0 < self.horizon <= 28800:
            raise ValueError("observation horizon outside the nominal workday")
        if type(self.replication) is not int or self.replication < 0:
            raise ValueError("replication must be a nonnegative integer")
        if type(self.root_seed) is not int or self.root_seed < 0:
            raise ValueError("root seed must be a nonnegative integer")

    @property
    def seed(self) -> int:
        rng = make_rng(self.root_seed, "experiment.scenario.v1", (self.replication,))
        return int(rng.bit_generator.random_raw())

    @classmethod
    def from_dict(cls, row: dict) -> RunSpec:
        return cls(**{**row, "condition": OperatingCondition(**row["condition"])})


def digest(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def identity(spec: RunSpec, provenance: dict) -> str:
    return f"{spec.architecture[0]}-{digest((asdict(spec), provenance))[:24]}"


def provenance_for(archive: Path) -> dict:
    source = Path(__file__).parent
    files = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(source.glob("*.py"))
    }
    return {
        "source_sha256": digest(files),
        "catalogue_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "python": platform.python_version(),
        "execution_platform": platform.platform(),
    }


def write(path: Path, payload: object) -> None:
    staging = path.with_suffix(".tmp")
    staging.write_text(json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n")
    staging.replace(path)


def execute(
    spec: RunSpec, root: Path, archive: Path, provenance: dict, retry: bool = False
) -> dict:
    identifier = identity(spec, provenance)
    directory = root / identifier
    directory.mkdir(parents=True, exist_ok=True)
    status = directory / "status.json"
    row = {
        "run_id": identifier,
        "spec": asdict(spec),
        "scenario_seed": spec.seed,
        "scenario_id": f"{spec.root_seed}:{spec.replication}",
        "provenance": provenance,
    }
    with (directory / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {**row, "status": "locked", "output": str(directory)}
        attempts = sorted(directory.glob("attempt-*"))
        if status.exists():
            previous = json.loads(status.read_text())
            if any(previous[key] != value for key, value in row.items()):
                raise ValueError(f"incompatible run metadata in {directory}")
            if previous["status"] == "complete":
                if not (Path(previous["output"]) / "COMPLETE.json").is_file():
                    raise ValueError(f"missing completion marker in {directory}")
                return previous
            if not retry:
                return previous
        attempt = directory / f"attempt-{len(attempts) + 1:04d}"
        attempt.mkdir()
        row.update(status="running", output=str(attempt), attempt=len(attempts) + 1)
        write(status, row)
        write(attempt / "status.json", row)
        start = perf_counter()
        try:
            result = run(
                attempt / "telemetry",
                archive,
                horizon=spec.horizon,
                seed=spec.seed,
                architecture=spec.architecture,
                condition=spec.condition,
                run_id=identifier,
            )
            telemetry = attempt / "telemetry"
            if not (telemetry / "COMPLETE.json").is_file() or result["time"] != spec.horizon:
                raise RuntimeError("missing complete fixed-horizon realization")
            row.update(status="complete", output=str(telemetry), result=result)
        except Exception:
            row.update(status="failed", error=traceback.format_exc())
        row["runtime_seconds"] = perf_counter() - start
        write(attempt / "status.json", row)
        write(status, row)
        return row


def paired(records: list[dict]) -> dict:
    grouped: dict[str, dict[str, dict]] = {}
    for record in records:
        factors = dict(record["spec"])
        architecture = factors.pop("architecture")
        key = digest((factors, record.get("provenance")))
        group = grouped.setdefault(key, {})
        if architecture in group:
            raise ValueError("duplicate architecture in pair")
        group[architecture] = record
    differences, unmatched = [], []
    for _, group in sorted(grouped.items()):
        if len(group) != 2 or any(r["status"] != "complete" for r in group.values()):
            unmatched.append({k: r["run_id"] for k, r in group.items()})
            continue
        c, d = group["centralized"], group["decentralized"]
        costs = [sum(row["result"]["costs"].values()) for row in (c, d)]
        differences.append(
            {
                "replication": c["spec"]["replication"],
                "spec": c["spec"],
                "centralized": costs[0],
                "decentralized": costs[1],
                "difference": costs[1] - costs[0],
            }
        )
    differences.sort(key=lambda row: (digest(row["spec"]["condition"]), row["replication"]))
    values = [row["difference"] for row in differences]
    # Means across different conditions do not identify a condition-specific estimand.
    groups: dict[str, list[float]] = {}
    for row in differences:
        key = digest(
            {k: v for k, v in row["spec"].items() if k not in ("architecture", "replication")}
        )
        groups.setdefault(key, []).append(row["difference"])
    stats = {key: summary(values) for key, values in groups.items()}
    return {
        "pairs": differences,
        "unmatched": unmatched,
        "by_condition": stats,
        "summary": summary(values) if len(groups) == 1 else None,
    }


def summary(values: list[float]) -> dict:
    sd = stdev(values) if len(values) > 1 else None
    return {
        "n": len(values),
        "mean": mean(values) if values else None,
        "sd": sd,
        "se": sd / sqrt(len(values)) if sd is not None else None,
    }


def run_batch(
    specs: list[RunSpec], root: Path, archive: Path, workers: int, retry: bool
) -> list[dict]:
    provenance = provenance_for(archive)
    if len(set(specs)) != len(specs):
        raise ValueError("duplicate run in batch")
    if workers < 1:
        raise ValueError("workers must be positive")
    if workers == 1:
        return [execute(spec, root, archive, provenance, retry) for spec in specs]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(execute, spec, root, archive, provenance, retry) for spec in specs]
        return [future.result() for future in futures]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("catalogue", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument(
        "--retry", action="store_true", help="retain and rerun failed/interrupted attempts"
    )
    args = parser.parse_args()
    specs = [RunSpec.from_dict(row) for row in json.loads(args.manifest.read_text())]
    args.output.mkdir(parents=True, exist_ok=True)
    rows = run_batch(
        specs, args.output.resolve(), args.catalogue.resolve(), args.workers, args.retry
    )
    batch_key = digest([asdict(spec) for spec in specs])[:24]
    write(args.output / f"batch-{batch_key}.json", {"runs": rows, **paired(rows)})
    print(json.dumps({"batch": batch_key, "statuses": [row["status"] for row in rows]}))
    if any(row["status"] != "complete" for row in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
