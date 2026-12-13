#!/usr/bin/env python3
"""Build the immutable ME570 final-campaign and smoke manifests."""

from __future__ import annotations

import hashlib
import json
from itertools import product
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "outputs" / "p4-production"
REPLICATIONS = tuple(range(100, 112))
ARCHITECTURES = ("centralized", "decentralized")
HORIZON = 28800


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def experiment_1_specs() -> list[dict]:
    specs = []
    for replication, architecture, arrival, pedestrian in product(
        REPLICATIONS, ARCHITECTURES, (0.5, 1.0, 1.5, 2.0), ("nominal", "no-trips")
    ):
        specs.append(
            {
                "architecture": architecture,
                "condition": {
                    "arrival_multiplier": arrival,
                    "initial_state": "balanced-wip-v1",
                    "operation_mean_multiplier": 1.0,
                    "pedestrian": pedestrian,
                    "rush_fraction": 0.0,
                    "rush_compression": 1.0,
                },
                "replication": replication,
                "horizon": HORIZON,
                "root_seed": 570,
            }
        )
    return specs


def experiment_2_specs() -> list[dict]:
    specs = []
    for replication, architecture, operation, rush in product(
        REPLICATIONS,
        ARCHITECTURES,
        (26.785714285714285, 53.57142857142857, 75.89285714285714),
        ((0.0, 1.0), (0.1, 0.5)),
    ):
        rush_fraction, rush_compression = rush
        specs.append(
            {
                "architecture": architecture,
                "condition": {
                    "arrival_multiplier": 1.0,
                    "initial_state": "balanced-wip-v1",
                    "operation_mean_multiplier": operation,
                    "pedestrian": "nominal",
                    "rush_fraction": rush_fraction,
                    "rush_compression": rush_compression,
                },
                "replication": replication,
                "horizon": HORIZON,
                "root_seed": 570,
            }
        )
    return specs


def write_json(path: Path, payload: list[dict]) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n")


def main() -> None:
    experiment_1 = experiment_1_specs()
    experiment_2 = experiment_2_specs()
    campaign = experiment_1 + experiment_2
    OUTPUT.mkdir(parents=True, exist_ok=True)
    write_json(OUTPUT / "experiment-1.json", experiment_1)
    write_json(OUTPUT / "experiment-2.json", experiment_2)
    write_json(OUTPUT / "campaign.json", campaign)

    for wave_number, (start, end) in enumerate(((100, 103), (104, 107), (108, 111)), 1):
        wave = [row for row in campaign if start <= row["replication"] <= end]
        write_json(OUTPUT / f"wave-{wave_number}.json", wave)

    smoke = [
        {
            "architecture": "centralized",
            "condition": {
                "arrival_multiplier": 1.0,
                "initial_state": "balanced-wip-v1",
                "operation_mean_multiplier": 1.0,
                "pedestrian": "nominal",
                "rush_fraction": 0.0,
                "rush_compression": 1.0,
            },
            "replication": 1200,
            "horizon": 300,
            "root_seed": 570,
        },
        {
            "architecture": "decentralized",
            "condition": {
                "arrival_multiplier": 1.0,
                "initial_state": "balanced-wip-v1",
                "operation_mean_multiplier": 53.57142857142857,
                "pedestrian": "nominal",
                "rush_fraction": 0.1,
                "rush_compression": 0.5,
            },
            "replication": 1201,
            "horizon": 300,
            "root_seed": 570,
        },
    ]
    write_json(OUTPUT / "smoke.json", smoke)

    with (OUTPUT / "checksums.txt").open("w") as checksums:
        for path in sorted(OUTPUT.glob("*.json")):
            checksums.write(f"{digest(path)}  {path.relative_to(ROOT)}\n")


if __name__ == "__main__":
    main()
