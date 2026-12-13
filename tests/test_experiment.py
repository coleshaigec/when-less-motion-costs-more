"""Commissioning harness identity, integrity, conservation and paired estimand."""

from dataclasses import asdict, replace
from math import log
from pathlib import Path

import pytest

from autonomy_at_scale import experiment
from autonomy_at_scale.centralized_scenario import OperatingCondition
from autonomy_at_scale.experiment import RunSpec, execute, identity, paired
from autonomy_at_scale.production_economics import Economics
from autonomy_at_scale.random_streams import make_rng
from test_production import Driver


def spec(**kwargs):
    return RunSpec("centralized", OperatingCondition(initial_state="balanced-wip-v1"), 0, **kwargs)


def test_01_08_09_identity_seed_and_conditional_scaling():
    initial = spec()
    restored = RunSpec.from_dict(asdict(initial))
    assert identity(initial, {}) == identity(restored, {})
    variants = (
        replace(initial, architecture="decentralized"),
        replace(initial, replication=1),
        replace(initial, condition=replace(initial.condition, arrival_multiplier=2)),
        replace(initial, condition=replace(initial.condition, latency_mean=2)),
        replace(initial, condition=replace(initial.condition, initial_state="empty")),
    )
    assert len({identity(item, {}) for item in (initial, *variants)}) == 6
    assert identity(initial, {}) != identity(
        replace(initial, condition=replace(initial.condition, operation_mean_multiplier=2)), {}
    )
    assert initial.seed == replace(initial, architecture="decentralized").seed
    assert initial.seed != replace(initial, replication=1).seed
    assert make_rng(initial.seed, "fixture").random() == make_rng(restored.seed, "fixture").random()
    assert [OperatingCondition(arrival_multiplier=a).arrival_rates() for a in (0.5, 1, 2)] == [
        (0.002, 1 / 300),
        (0.004, 1 / 150),
        (0.008, 1 / 75),
    ]
    assert OperatingCondition(operation_mean_multiplier=2).arrival_rates() == (1 / 250, 1 / 150)


def test_workload_diagnostics_synthetic_and_actual_flow_mixture():
    from autonomy_at_scale.workload import (
        offered_processing_load,
        offered_transport_load,
        offered_workload,
    )

    q01, q10 = 1 / 600, 1 / 900
    pi0, pi1 = q10 / (q01 + q10), q01 / (q01 + q10)
    assert (pi0, pi1) == pytest.approx((0.4, 0.6), abs=1e-12)
    assert pi0 * (1 / 250) + pi1 * (1 / 150) == pytest.approx(0.0056, abs=1e-12)
    assert pytest.approx(20.16, abs=1e-12) == 0.0056 * 3600
    assert pytest.approx(12, abs=1e-12) == 2 / (1 / 6)
    assert pytest.approx(2, abs=1e-12) == 2 / 1

    class Distances:
        def distance(self, _source, _destination):
            return 100.0

    synthetic_station = offered_processing_load(0.01, 0.5, 100.0, 1)
    assert synthetic_station == pytest.approx(0.5, abs=1e-12)
    synthetic_transport = offered_workload(
        0.02,
        catalogue=Distances(),
        robot_count=5,
        operation_mean=12,
    )
    # 100 m / 1.5 m/s + 4 s handling = 70 2/3 s/order for this fixture.
    assert synthetic_transport["mean_robot_service_lower_bound_s_per_order"] == pytest.approx(
        100 / 1.5 + 4, abs=1e-12
    )
    assert synthetic_transport["offered_robot_load_per_robot"] == pytest.approx(
        0.02 * (100 / 1.5 + 4) / 5, abs=1e-12
    )
    assert offered_transport_load(0.02, 100, 5) == pytest.approx(0.4, abs=1e-12)


def test_scaled_operation_uses_scaled_nominal_deadline_baseline(tmp_path):
    import pyarrow.parquet as pq

    from autonomy_at_scale.centralized_scenario import run
    from autonomy_at_scale.facility import build_facility
    from autonomy_at_scale.route_catalogue import build_facility_catalogue

    archive = tmp_path / "facility.npz"
    build_facility_catalogue(build_facility()).save(archive)
    outputs = []
    deadlines = []
    for multiplier in (1, 2):
        condition = replace(
            OperatingCondition(initial_state="balanced-wip-v1"),
            operation_mean_multiplier=multiplier,
        )
        output = tmp_path / str(multiplier)
        result = run(
            output,
            archive,
            horizon=10,
            seed=570,
            architecture="centralized",
            condition=condition,
        )
        outputs.append(result["configuration"])
        releases = pq.read_table(output / "production.parquet").to_pylist()
        deadlines.append(next(row["original_deadline"] for row in releases if row["job"] == 0))
    assert outputs[0]["operation"] == {"shape": 2, "rate": pytest.approx(1 / 6)}
    assert outputs[1]["operation"] == {"shape": 2, "rate": pytest.approx(1 / 12)}
    assert outputs[1]["initial_orders"][0][1]["service"]["rate"] == pytest.approx(1 / 12)
    assert deadlines[1] - deadlines[0] == pytest.approx(24.0, abs=1e-9)


def test_03_inclusive_fixed_horizon():
    engine = Driver(100)
    history = []
    engine.at(100, lambda: history.append(engine.current_time))
    engine.at(101, lambda: history.append(engine.current_time))
    engine.run()
    assert engine.current_time == 100
    assert history == [100]


def test_04_exact_three_cost_components_and_no_terminal_penalty():
    # A saturated lateness interval [10,14] has marginal rate w*M = 3.
    curve = Economics(log(2) / 10, 2, 0.5)
    costs = 2 * 10, curve.lateness_between(1.5, 10, 14), curve.eta * 6
    assert costs == pytest.approx((20, 12, 3), abs=1e-12)
    assert sum(costs) == pytest.approx(35, abs=1e-12)


def test_12_13_preserved_failed_attempt_and_completed_resume(tmp_path, monkeypatch):
    archive = tmp_path / "catalogue"
    archive.write_text("fixture")
    condition = spec(horizon=100)
    calls = []

    def run(out, *_args, **_kwargs):
        calls.append(out)
        out.mkdir()
        (out / "partial.events").write_text("t=25")
        if len(calls) == 1:
            raise RuntimeError("fixture failure at 25")
        (out / "COMPLETE.json").write_text("{}")
        return {"time": 100}

    monkeypatch.setattr(experiment, "run", run)
    failed = execute(condition, tmp_path, archive, {})
    assert failed["status"] == "failed" and "failure at 25" in failed["error"]
    assert (Path(failed["output"]) / "telemetry" / "partial.events").is_file()
    assert execute(condition, tmp_path, archive, {}) == failed
    completed = execute(condition, tmp_path, archive, {}, retry=True)
    assert completed["status"] == "complete" and completed["attempt"] == 2
    assert execute(condition, tmp_path, archive, {}, retry=True) == completed
    assert len(calls) == 2
    assert identity(condition, {"version": 1}) != completed["run_id"]


def test_14_paired_arithmetic_and_unmatched():
    records = []
    for replication, (c, d) in enumerate(((100, 120), (90, 80), (110, 140))):
        for architecture, cost in zip(("centralized", "decentralized"), (c, d), strict=True):
            item = replace(spec(), architecture=architecture, replication=replication)
            records.append(
                {
                    "run_id": identity(item, {}),
                    "spec": asdict(item),
                    "status": "complete",
                    "result": {"costs": {"holding": cost}},
                }
            )
    result = paired(records)
    assert [r["difference"] for r in result["pairs"]] == [20, -10, 30]
    assert result["summary"]["mean"] == pytest.approx(40 / 3, abs=1e-12)
    assert result["summary"]["sd"] == pytest.approx(20.8166599947, abs=1e-9)
    assert result["summary"]["se"] == pytest.approx(12.0185042515, abs=1e-9)
    assert paired(list(reversed(records))) == result
    assert len(paired(records[:-1])["unmatched"]) == 1


def test_02_07_10_real_initial_wip_pairing_and_reference(tmp_path):
    import pyarrow.parquet as pq

    from autonomy_at_scale.centralized_scenario import run
    from autonomy_at_scale.facility import build_facility
    from autonomy_at_scale.route_catalogue import build_facility_catalogue

    catalogue = tmp_path / "facility.npz"
    build_facility_catalogue(build_facility()).save(catalogue)
    initial = spec().condition
    for name, architecture, condition in [
        ("c", "centralized", initial),
        ("d", "decentralized", initial),
        ("reference", "centralized", replace(initial, pedestrian="no-trips")),
        ("double", "decentralized", replace(initial, arrival_multiplier=2)),
    ]:
        output = tmp_path / name
        result = run(
            output, catalogue, horizon=400, seed=570, architecture=architecture, condition=condition
        )
        assert (result["initial_wip"], result["initial_transport"]) == (3, 2)
        assert result["jobs_released"] - result["jobs_completed"] == result["terminal_wip"]
        assert (
            result["transport_released"] - result["transport_completed"]
            == result["terminal_transport"]
        )
    reports = {
        name: pq.read_table(tmp_path / name / "production.parquet").to_pylist()
        for name in ("c", "d", "reference", "double")
    }

    def releases(rows):
        return [
            (
                r["job"],
                r["time"],
                r["original_deadline"],
                r["origin"],
                r["destination"],
                r["station"],
            )
            for r in rows
            if r["outcome"] == "release"
        ]

    assert releases(reports["c"]) == releases(reports["d"]) == releases(reports["reference"])
    assert releases(reports["c"])[:3] == releases(reports["double"])[:3]
    workers = [
        pq.read_table(tmp_path / name / "workforce.parquet") for name in ("c", "d", "reference")
    ]
    assert workers[0].equals(workers[1])
    assert workers[0].slice(0, 1).equals(workers[2].slice(0, 1))
    assert workers[2]["active"].to_pylist() == [0, 0]


def test_05_actual_production_conservation(monkeypatch):
    from autonomy_at_scale import production
    from test_production import job, setup

    monkeypatch.setattr(production, "sample_erlang", lambda *_: 1)
    engine, model = setup(horizon=10)
    for i in range(3):
        model.release(job(i))
    for i in range(5):
        model.schedule_release(job(i + 3, i + 1))
    for i in range(4):
        engine.at(2 * i + 2, lambda i=i: model.start_operation(i))
    history = []
    for time in (2.5, 6.5, 10):
        engine.at(time, lambda: history.append((model.released - 3, model.completed, model.wip)))
    engine.run()
    assert history == [(2, 0, 5), (5, 2, 6), (5, 4, 4)]
    assert all(wip - 3 - arrivals + departures == 0 for arrivals, departures, wip in history)


def test_06_actual_transport_conservation_and_identity(monkeypatch):
    from autonomy_at_scale import production
    from autonomy_at_scale.des import ROBOT
    from autonomy_at_scale.production import Leg
    from autonomy_at_scale.trajectory import TrajectorySegment
    from test_production import job, setup

    monkeypatch.setattr(production, "sample_erlang", lambda *_: 1)
    engine, model = setup(horizon=10)
    route = (Leg("A", "B"),)
    for i in range(2):
        model.release(job(i, route=route))
    for i in range(4):
        model.schedule_release(job(i + 2, i + 1, route=route))
    for robot in range(3):
        engine.register_entity(ROBOT, robot, TrajectorySegment(0, (0, 0), (0, 0), 10, 0))
    model.assign(0, 0)
    model.reassign(0, 1)
    reassigned = model.inspect(0).request
    assert reassigned is not None and reassigned.identifier == 0
    assert model._next_request == 2
    model.cancel_assignment(0)
    for robot in range(3):
        epoch = 2 + robot

        def pickup(r=robot):
            model.assign(r, r)
            model.start_pickup(r)

        engine.at(epoch, pickup)
        engine.schedule_motion_change(epoch + 1, ROBOT, robot, (3, 0), epoch + 2)
        engine.at(epoch + 2, lambda r=robot: model.start_dropoff(r))
    engine.run()
    assert (model._next_request, model.completed, len(model._requests)) == (6, 3, 3)
    assert len(model._requests) - 2 - 4 + 3 == 0


def test_11_actual_workstation_activity_and_unfinished_cost(tmp_path, monkeypatch):
    from autonomy_at_scale import production
    from test_production import job, read, setup

    monkeypatch.setattr(production, "sample_erlang", lambda *_: 6)
    engine, model = setup(horizon=10, output=tmp_path / "run")
    model.release(job(0, holding=2))
    model.release(job(1, holding=2))
    engine.at(0, lambda: model.start_operation(0))
    engine.at(11, lambda: model.start_operation(1))
    engine.run()
    rows = read(tmp_path / "run")
    start = next(r for r in rows if r["outcome"] == "processing_start")
    stop = next(r for r in rows if r["outcome"] == "processing_complete")
    assert (stop["time"] - start["time"], 10 - stop["time"] + start["time"]) == (6, 4)
    assert model.wip == 1
    assert model.costs().holding == 32
    assert any(r["outcome"] == "unfinished" and r["job"] == 1 for r in rows)
