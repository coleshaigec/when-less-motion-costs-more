#!/usr/bin/env python3
"""Validate final-campaign manifests through the production RunSpec constructors."""

from __future__ import annotations

import argparse
import hashlib
import json
from itertools import product
from pathlib import Path

import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from autonomy_at_scale.centralized_scenario import PEDESTRIAN_CONDITIONS, OperatingCondition
from autonomy_at_scale.experiment import RunSpec
from autonomy_at_scale.random_streams import make_rng
from autonomy_at_scale.route_catalogue import RouteCatalogue
from autonomy_at_scale.facility import build_facility
from autonomy_at_scale.workload import offered_workload


REPLICATIONS = set(range(100, 112))
ARCHITECTURES = ("centralized", "decentralized")
EXPERIMENT_1_LOADS = (0.5, 1.0, 1.5, 2.0)
EXPERIMENT_2_OPERATIONS = (26.785714285714285, 53.57142857142857, 75.89285714285714)
EXPERIMENT_2_RUSH = ((0.0, 1.0), (0.1, 0.5))
CALIBRATION_REPLICATIONS = {0, 1}


def assert_true(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def load_specs(path: Path) -> list[RunSpec]:
    payload = json.loads(path.read_text())
    assert_true(isinstance(payload, list), f"{path}: manifest is not an array")
    specs = [RunSpec.from_dict(row) for row in payload]
    assert_true(len(set(specs)) == len(specs), f"{path}: duplicate effective RunSpec")
    return specs


def canonical(row: RunSpec) -> tuple:
    condition = row.condition
    return (
        row.architecture,
        row.replication,
        row.root_seed,
        row.horizon,
        condition.arrival_multiplier,
        condition.initial_state,
        condition.operation_mean_multiplier,
        condition.pedestrian,
        condition.rush_fraction,
        condition.rush_compression,
        condition.latency_shape,
        condition.latency_mean,
    )


def is_experiment_1(spec: RunSpec) -> bool:
    condition = spec.condition
    return (
        condition.operation_mean_multiplier == 1.0
        and condition.rush_fraction == 0.0
        and condition.rush_compression == 1.0
    )


def is_experiment_2(spec: RunSpec) -> bool:
    return spec.condition.operation_mean_multiplier in EXPERIMENT_2_OPERATIONS


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("campaign")
    parser.add_argument("catalogue")
    parser.add_argument("--wave", action="append", default=[], type=Path)
    args = parser.parse_args()

    campaign = load_specs(Path(args.campaign))
    assert_true(len(campaign) == 336, "exactly 336 total valid run specifications")
    experiment_1 = [row for row in campaign if is_experiment_1(row)]
    experiment_2 = [row for row in campaign if is_experiment_2(row)]
    assert_true(len(experiment_1) == 192, "exactly 192 Experiment 1 specifications")
    assert_true(len(experiment_2) == 144, "exactly 144 Experiment 2 specifications")

    assert_true(set(PEDESTRIAN_CONDITIONS) == {"nominal", "no-trips"}, "pedestrian enum mismatch")
    assert_true("nominal" in PEDESTRIAN_CONDITIONS, "nominal pedestrian condition missing")
    assert_true(len({row.seed for row in campaign}) == 12, "derived scenario seeds are not 12")
    assert_true(REPLICATIONS.isdisjoint(CALIBRATION_REPLICATIONS), "replication sets overlap")

    expected_1 = set(
        (
            architecture,
            replication,
            arrival,
            pedestrian,
            1.0,
            0.0,
            1.0,
        )
        for architecture, replication, arrival, pedestrian in product(
            ARCHITECTURES, REPLICATIONS, EXPERIMENT_1_LOADS, ("nominal", "no-trips")
        )
    )
    actual_1 = {
        (
            row.architecture,
            row.replication,
            row.condition.arrival_multiplier,
            row.condition.pedestrian,
            row.condition.operation_mean_multiplier,
            row.condition.rush_fraction,
            row.condition.rush_compression,
        )
        for row in experiment_1
    }
    assert_true(actual_1 == expected_1, "Experiment 1 canonical Cartesian product mismatch")

    expected_2 = set(
        (
            architecture,
            replication,
            operation,
            rush_fraction,
            rush_compression,
        )
        for architecture, replication, operation, rush in product(
            ARCHITECTURES, REPLICATIONS, EXPERIMENT_2_OPERATIONS, EXPERIMENT_2_RUSH
        )
        for rush_fraction, rush_compression in (rush,)
    )
    actual_2 = {
        (
            row.architecture,
            row.replication,
            row.condition.operation_mean_multiplier,
            row.condition.rush_fraction,
            row.condition.rush_compression,
        )
        for row in experiment_2
    }
    assert_true(actual_2 == expected_2, "Experiment 2 canonical Cartesian product mismatch")

    for row in campaign:
        condition = row.condition
        assert_true(row.horizon == 28800, "non-workday horizon")
        assert_true(condition.initial_state == "balanced-wip-v1", "wrong initial state")
        assert_true(row.root_seed == 570, "wrong root seed")
        if is_experiment_1(row):
            assert_true(condition.operation_mean_multiplier == 1.0, "Experiment 1 operation scale changed")
            assert_true(
                abs(condition.arrival_multiplier - 1.0) <= 2.0
                and condition.arrival_multiplier in EXPERIMENT_1_LOADS,
                "Experiment 1 arrival scale mismatch",
            )
        if is_experiment_2(row):
            assert_true(condition.arrival_multiplier == 1.0, "Experiment 2 arrival scale changed")

    assert_true(len(campaign) == len(set(canonical(row) for row in campaign)), "duplicate effective run")

    for replication in sorted(REPLICATIONS):
        rows = [row for row in campaign if row.replication == replication]
        assert_true(len(rows) == 28, f"replication {replication}: not 28 specifications")
        assert_true(
            sum(row.architecture == "centralized" for row in rows) == 14,
            f"replication {replication}: wrong centralized count",
        )
        assert_true(
            sum(row.architecture == "decentralized" for row in rows) == 14,
            f"replication {replication}: wrong decentralized count",
        )
        seeds = {row.seed for row in rows}
        assert_true(len(seeds) == 1, f"replication {replication}: scenario seed mismatch")

    catalogue = Path(args.catalogue)
    archive = build_facility()
    from autonomy_at_scale.route_catalogue import RouteCatalogue
    route_catalogue = RouteCatalogue.load(catalogue, archive)
    for target in (0.30, 0.60, 0.85):
        closest = min(
            EXPERIMENT_2_OPERATIONS,
            key=lambda operation: abs(
                offered_workload(
                    0.0056,
                    catalogue=route_catalogue,
                    operation_mean=12.0 * operation,
                )["maximum_station_offered_load"]
                - target
            ),
        )
        actual_load = offered_workload(
            0.0056,
            catalogue=route_catalogue,
            operation_mean=12.0 * closest,
        )["maximum_station_offered_load"]
        assert_true(abs(actual_load - target) <= 1e-12, f"offered load target mismatch: {target}")

    waves = [load_specs(path) for path in args.wave]
    assert_true(len(waves) == 3, "three wave manifests required")
    for number, wave in enumerate(waves, 1):
        assert_true(len(wave) == 112, f"wave {number}: not 112 specifications")
        assert_true(len(set(canonical(row) for row in wave)) == 112, f"wave {number}: duplicate")

    for replication in sorted(REPLICATIONS):
        for arrival in EXPERIMENT_1_LOADS:
            matched = [
                row
                for row in campaign
                if is_experiment_1(row)
                and row.replication == replication
                and row.condition.arrival_multiplier == arrival
            ]
            four = {
                (row.architecture, row.condition.pedestrian)
                for row in matched
            }
            assert_true(
                four == {
                    ("centralized", "nominal"),
                    ("centralized", "no-trips"),
                    ("decentralized", "nominal"),
                    ("decentralized", "no-trips"),
                },
                f"replication {replication}, arrival {arrival}: incomplete Experiment 1 contrast",
            )
        for operation in EXPERIMENT_2_OPERATIONS:
            matched = [
                row
                for row in campaign
                if is_experiment_2(row)
                and row.replication == replication
                and row.condition.operation_mean_multiplier == operation
            ]
            four = {
                (
                    row.architecture,
                    "treatment" if row.condition.rush_fraction == 0.1 else "control",
                )
                for row in matched
            }
            assert_true(
                four == {
                    ("centralized", "control"),
                    ("centralized", "treatment"),
                    ("decentralized", "control"),
                    ("decentralized", "treatment"),
                },
                f"replication {replication}, operation {operation}: incomplete Experiment 2 contrast",
            )

    print(
        json.dumps(
            {
                "valid": True,
                "total": len(campaign),
                "experiment_1": len(experiment_1),
                "experiment_2": len(experiment_2),
                "waves": [len(wave) for wave in waves],
                "replications": len(REPLICATIONS),
                "seeds": len({row.seed for row in campaign}),
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
