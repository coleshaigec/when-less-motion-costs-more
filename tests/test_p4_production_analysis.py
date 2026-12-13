import hashlib
import json

import pytest
from p4_production import (
    _bins_for_intervals,
    _cumulative,
    _deserialize_analysis_extra,
    _interaction_row,
    _read_run_checkpoint,
    _serialize_analysis_extra,
    _service_sample_residual,
    _synthetic_factorial_cardinalities,
    _write_json_atomic,
    conservation,
    integrate_events,
    summarize,
)


def test_paired_estimator_uses_replication_level_differences_and_sample_sd():
    centralized = [100, 90, 110]
    decentralized = [120, 80, 140]
    differences = [
        d - c for c, d in zip(centralized, decentralized, strict=True)
    ]

    estimate = summarize(differences)

    assert differences == [20, -10, 30]
    assert estimate["mean"] == pytest.approx(40 / 3)
    assert estimate["sd"] == pytest.approx(20.8166599947)
    assert estimate["se"] == pytest.approx(12.0185042515, abs=1e-9)
    assert (estimate["positive"], estimate["negative"], estimate["zero"]) == (2, 1, 0)


def test_four_realization_interaction_uses_treatment_minus_reference():
    reference = {
        "centralized_run_id": "c-reference",
        "decentralized_run_id": "d-reference",
        "difference_total": 10,
        "difference_holding": 10,
        "difference_lateness": 0,
        "difference_motion": 0,
    }
    treatment = {
        "centralized_run_id": "c-treatment",
        "decentralized_run_id": "d-treatment",
        "difference_total": 30,
        "difference_holding": 20,
        "difference_lateness": 10,
        "difference_motion": 0,
    }

    result = _interaction_row(
        "experiment1",
        100,
        1.0,
        None,
        "pedestrian",
        reference,
        treatment,
    )

    assert result["reference_difference_total"] == 10
    assert result["treatment_difference_total"] == 30
    assert result["interaction_total"] == 20
    assert result["component_interaction_sum_residual"] == 0


def test_production_conservation_includes_initial_wip():
    assert conservation(initial=3, arrivals=5, completions=4) == 4


def test_event_integration_is_exact_over_piecewise_constant_intervals():
    terminal, area = integrate_events(
        [(0, 2), (10, 3), (20, -4)],
        30,
    )

    assert terminal == 1
    assert area == 80
    assert area / 30 == pytest.approx(8 / 3)


def test_interval_bins_are_cumulative_at_their_right_boundary():
    cumulative = _cumulative(_bins_for_intervals([(0, 60)], 120, 60))

    assert cumulative == [0, 60, 60]


def test_real_aggregation_validates_factorial_table_cardinalities():
    assert _synthetic_factorial_cardinalities() == {
        "runs": 336,
        "architectural_pairs": 168,
        "condition_metric_summaries": 56,
        "four_realization_interactions": 84,
        "interaction_metric_summaries": 28,
    }


def test_processing_load_matching_scales_only_processing_samples():
    processing_residual, processing_scaled = _service_sample_residual(
        "processing_start",
        24,
        36,
        2,
        3,
        compare_service_scale=True,
    )
    handling_residual, handling_scaled = _service_sample_residual(
        "pickup_start",
        2,
        2,
        2,
        3,
        compare_service_scale=True,
    )

    assert processing_scaled and processing_residual == 0
    assert not handling_scaled and handling_residual == 0


def test_per_run_checkpoint_round_trips_service_sample_keys():
    extra = {
        "exogenous": {
            "release_rows": [],
            "service_samples": {(17, 2, "processing_start"): 12.5},
        },
        "order_classes": [],
    }

    restored = _deserialize_analysis_extra(_serialize_analysis_extra(extra))

    assert restored == extra


def test_run_checkpoint_is_bound_to_its_manifest_record(tmp_path):
    record = {"run_id": "c-test", "spec": {"replication": 100}}
    payload = {
        "run_id": record["run_id"],
        "record_sha256": hashlib.sha256(
            json.dumps(
                record, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode()
        ).hexdigest(),
        "metric": {"run_id": record["run_id"]},
        "temporal": [],
        "episodes": [],
        "extra": _serialize_analysis_extra(
            {"exogenous": {"service_samples": {}}, "order_classes": []}
        ),
    }
    checkpoint = tmp_path / "c-test.json"
    _write_json_atomic(checkpoint, payload)

    assert _read_run_checkpoint(checkpoint, record)[0] == payload["metric"]
    with pytest.raises(ValueError, match="does not match"):
        _read_run_checkpoint(checkpoint, {"run_id": "c-test", "spec": {"replication": 101}})
