"""Validate container experiment inputs and summarize recorded run statuses."""

import json
import os
import runpy
import subprocess
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from autonomy_at_scale.experiment import RunSpec, digest, provenance_for
from autonomy_at_scale.facility import build_facility
from autonomy_at_scale.route_catalogue import RouteCatalogue

RESULTS = Path("/results")
MANIFEST = Path("/inputs/manifest.json")
CATALOGUE = Path("/inputs/catalogue.npz")


def status() -> None:
    paths = sorted(
        (
            *RESULTS.glob("[cd]-*/status.json"),
            *RESULTS.glob("output-wave*/[cd]-*/status.json"),
            *RESULTS.glob("scc-results/output-wave*/[cd]-*/status.json"),
        )
    )
    counts = Counter(complete=0, failed=0, running=0, incomplete=0)
    noncomplete = []
    for path in paths:
        row = json.loads(path.read_text())
        state = row["status"]
        if state == "complete":
            attempt = path.parent / f"attempt-{row['attempt']:04d}"
            if not (attempt / "telemetry" / "COMPLETE.json").is_file():
                state = "incomplete"
        counts[state] += 1
        if state != "complete":
            noncomplete.append({"run_id": row["run_id"], "status": state})
    print(json.dumps({"recorded_runs": len(paths), "counts": counts, "noncomplete": noncomplete}))


def experiment(mode: str) -> int:
    workers = int(os.environ["WORKERS"])
    if workers < 1:
        raise ValueError("WORKERS must be positive")
    retry = os.environ["RETRY"]
    if retry not in ("0", "1"):
        raise ValueError("RETRY must be 0 or 1")
    payload = MANIFEST.read_bytes()
    rows = json.loads(payload)
    if not isinstance(rows, list) or not rows:
        raise ValueError("MANIFEST must contain a nonempty JSON list of RunSpecs")
    specs = [RunSpec.from_dict(row) for row in rows]
    if len(set(specs)) != len(specs):
        raise ValueError("duplicate effective RunSpec in manifest")
    print(f"Prescribed runs: {len(specs)}  Workers: {workers}  Retry: {retry}", flush=True)

    if mode == "smoke" and (len(specs) != 2 or max(s.horizon for s in specs) > 300):
        raise ValueError("smoke requires two runs of at most 300 simulated seconds each")
    if len(specs) >= 336 and os.environ.get("ACK_FULL_CAMPAIGN") != "1":
        generator = runpy.run_path(str(Path(__file__).parent / "scc/build-production-manifests.py"))
        original = {
            RunSpec.from_dict(row)
            for row in generator["experiment_1_specs"]() + generator["experiment_2_specs"]()
        }
        if original.issubset(specs):
            raise ValueError("the original full campaign requires ACK_FULL_CAMPAIGN=1")

    RouteCatalogue.load(CATALOGUE, build_facility())
    batch_key = digest([asdict(spec) for spec in specs])[:24]
    batch = RESULTS / f"batch-{batch_key}.json"
    if batch.is_file():
        provenance = provenance_for(CATALOGUE)
        previous = json.loads(batch.read_text())["runs"]
        if any(
            row["provenance"] != provenance or not Path(row["output"]).is_relative_to(RESULTS)
            for row in previous
        ):
            raise ValueError(
                f"{batch.name} belongs to another execution environment. Use a new OUTPUT."
            )

    # Execute the exact manifest bytes that passed preflight.
    with TemporaryDirectory() as scratch:
        validated = Path(scratch) / MANIFEST.name
        validated.write_bytes(payload)
        command = [
            sys.executable,
            "-m",
            "autonomy_at_scale.experiment",
            str(validated),
            str(CATALOGUE),
            str(RESULTS),
            "--workers",
            str(workers),
        ]
        if retry == "1":
            command.append("--retry")
        return subprocess.run(command, check=False).returncode


if __name__ == "__main__":
    try:
        if sys.argv[1] == "status":
            status()
        else:
            sys.exit(experiment(sys.argv[1]))
    except (ValueError, TypeError, OSError, KeyError) as error:
        sys.exit(str(error))
