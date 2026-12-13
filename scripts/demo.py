"""Run the existing simulator and recorder for a short animated demonstration."""

import os
import shutil
import subprocess
import sys
from math import isfinite
from pathlib import Path
from tempfile import mkdtemp
from time import perf_counter


def main() -> int:
    start = perf_counter()
    architecture = os.environ["DEMO_ARCH"]
    if architecture not in ("centralized", "decentralized"):
        raise SystemExit("DEMO_ARCH must be centralized or decentralized.")

    try:
        seed = int(os.environ["DEMO_SEED"])
        horizon = float(os.environ["DEMO_HORIZON"])
    except ValueError as error:
        raise SystemExit(
            "DEMO_SEED must be an integer and DEMO_HORIZON must be numeric."
        ) from error
    if seed < 0:
        raise SystemExit("DEMO_SEED must be nonnegative.")
    if not isfinite(horizon) or not 0 < horizon <= 600:
        raise SystemExit("DEMO_HORIZON must be greater than 0 and at most 600 simulated seconds.")

    requested_format = os.environ["DEMO_FORMAT"]
    if requested_format not in ("auto", "mp4", "gif"):
        raise SystemExit("DEMO_FORMAT must be auto, mp4, or gif.")
    ffmpeg = shutil.which("ffmpeg")
    if requested_format == "mp4" and not ffmpeg:
        raise SystemExit("MP4 requires FFmpeg on PATH. Set DEMO_FORMAT=gif or install FFmpeg.")
    suffix = ("mp4" if ffmpeg else "gif") if requested_format == "auto" else requested_format

    output_root = os.environ["DEMO_OUTPUT"]
    if not output_root:
        raise SystemExit("DEMO_OUTPUT must name an output directory.")
    root = Path(output_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    output = Path(mkdtemp(prefix="run-", dir=root))
    catalogue = output / "catalogue.npz"
    telemetry = output / "telemetry"
    summary = telemetry / "central-summary.json"
    animation = output / f"fleet.{suffix}"
    env = {**os.environ, "MPLBACKEND": "Agg"}
    python = [sys.executable, "-m"]

    print(f"Demo output: {output}", flush=True)
    try:
        catalogue_start = perf_counter()
        subprocess.run(
            [*python, "autonomy_at_scale.route_catalogue", str(catalogue)],
            env=env,
            stdout=subprocess.DEVNULL,
            check=True,
        )
        print(f"Catalogue generation: {perf_counter() - catalogue_start:.2f} s", flush=True)
        simulation_start = perf_counter()
        subprocess.run(
            [
                *python,
                "autonomy_at_scale.centralized_scenario",
                str(telemetry),
                str(catalogue),
                "--architecture",
                architecture,
                "--seed",
                str(seed),
                "--horizon",
                str(horizon),
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            check=True,
        )
        print(
            f"Simulation: {perf_counter() - simulation_start:.2f} s wall "
            f"({horizon:g} s simulated, {architecture}, seed {seed})",
            flush=True,
        )
        render_start = perf_counter()
        # Bound the frame count, including when Pillow holds GIF frames in memory.
        speed = max(20.0, horizon / 14)
        subprocess.run(
            [
                *python,
                "autonomy_at_scale.render_run",
                "--run-dir",
                str(telemetry),
                "--output",
                str(animation),
                "--fps",
                "10",
                "--speed",
                str(speed),
            ],
            env=env,
            check=True,
        )
        print(f"Rendering: {perf_counter() - render_start:.2f} s")
    except subprocess.CalledProcessError as error:
        print(f"Demo command failed. Inspect {output}", file=sys.stderr)
        return error.returncode

    print(f"Animation: {animation}")
    print(f"Summary:   {summary}")
    print(f"Telemetry: {telemetry}")
    print(f"Total demo wall time: {perf_counter() - start:.2f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
