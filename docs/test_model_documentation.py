from itertools import pairwise
from pathlib import Path


def test_pedestrian_configuration_is_documented() -> None:
    docs = Path(__file__).resolve().parent
    model = (docs / "models" / "pedestrian-dynamics.md").read_text()
    boundaries = [0, 10, 120, 125, 135, 140, 240, 245, 270, 275, 360, 365, 375, 380, 470, 480]

    assert all(f"| {a} | {b} |" in model for a, b in pairwise(boundaries))
    for required in (
        r"\sum_i n_i",
        "S_i",
        "p_{ij}",
        "1/1800",
        "1/60",
        "1/3600",
        "0.85",
        "0.95",
        "0.98",
        "reference participation",
        r"\pi Q=0",
        r"\pi c=1",
        "1/120",
        "(0.7,1.6)",
        r"\lambda_{ij}",
        r"\bar\Lambda",
        r"\Lambda/\bar\Lambda",
        "pedestrian.modulation",
        "pedestrian.candidates",
        "pedestrian.acceptance",
        "pedestrian.origin",
        "pedestrian.destination",
        r"\operatorname{Triangular}",
        r"\dot x",
        "unbounded",
        "stragglers",
        "phenomenological",
        "synthetic",
        "calibration",
    ):
        assert required in model
    assert "(models/pedestrian-dynamics.md)" in (docs / "README.md").read_text()


def test_pedestrian_execution_is_documented() -> None:
    model = (Path(__file__).resolve().parent / "models" / "pedestrian-dynamics.md").read_text()
    for item in (
        "X_p(t)",
        "0.08166666666666667",
        "0.7^4/15",
        "0.075",
        "8/9",
        "1/9",
        r"\operatorname{Exp}(q_{\rm resume})",
        r"10^{-9}",
        "absolute behavioral deadline",
        "behavioral token",
        "trajectory generation",
        "precedence 10",
        "precedence 20",
        "pedestrian.walking_speed",
        "pedestrian.walking_behavior",
        "pedestrian.pause_duration",
        "censored",
        "workforce table v1",
        "recorded realized interval",
        "endpoint disk",
        "touching intervals",
        "specialized labor assignments",
        "empirical validation",
        "crossing unavailability",
    ):
        assert item in model
