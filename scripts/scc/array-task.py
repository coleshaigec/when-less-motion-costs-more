#!/usr/bin/env python3
"""Validate a manifest and execute a single Grid Engine task."""

import argparse
import hashlib
import json
import platform
from pathlib import Path

import numpy as np
import pyarrow as pa
import scipy
import shapely

from autonomy_at_scale.experiment import RunSpec, execute, provenance_for


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_specs(payload: bytes) -> list[RunSpec]:
    rows = json.loads(payload)
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected a nonempty JSON manifest list")
    specs = [RunSpec.from_dict(row) for row in rows]
    if len(set(specs)) != len(specs):
        raise ValueError("duplicate effective RunSpec in manifest")
    return specs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    validate = actions.add_parser("validate")
    validate.add_argument("manifest", type=Path)
    run = actions.add_parser("run")
    run.add_argument("input", type=Path)
    run.add_argument("output", type=Path)
    run.add_argument("task_id", type=int)
    run.add_argument("inputs_sha", help="SHA-256 of inputs.sha256 at submission")
    run.add_argument("image_sha", help="SHA-256 of the sealed Singularity image")
    args = parser.parse_args()

    if args.action == "validate":
        print(len(read_specs(args.manifest.read_bytes())))
        return

    hashes = (args.input / "inputs.sha256").read_bytes()
    if sha256(hashes) != args.inputs_sha:
        raise ValueError("input checksum list changed after submission")
    expected = {}
    for line in hashes.decode("ascii").splitlines():
        digest, name = line.split()
        expected[name] = digest
    manifest = (args.input / "manifest.json").read_bytes()
    if sha256(manifest) != expected["manifest.json"]:
        raise ValueError("manifest differs from the submitted input")
    specs = read_specs(manifest)
    for name in ("array-task.py", "run-array.sh"):
        payload = (args.input / name).read_bytes()
        if sha256(payload) != expected[name]:
            raise ValueError(f"{name} differs from the submitted input")
    if not 1 <= args.task_id <= len(specs):
        raise ValueError(f"task {args.task_id} outside array range 1-{len(specs)}")

    catalogue = args.input / "catalogue.npz"
    provenance = provenance_for(catalogue)
    if provenance["catalogue_sha256"] != expected[catalogue.name]:
        raise ValueError("catalogue differs from the submitted input")
    # Keep host kernel details in the task log. The sealed image defines the
    # execution environment across SCC nodes for the persisted run identity.
    print(json.dumps({"host_platform": provenance.pop("execution_platform")}), flush=True)
    provenance.update(
        execution_platform=f"{platform.system()}-{platform.machine()}",
        image_sha256=args.image_sha,
        adapter_sha256=expected["array-task.py"],
        launcher_sha256=expected["run-array.sh"],
        numpy=np.__version__,
        scipy=scipy.__version__,
        pyarrow=pa.__version__,
        shapely=shapely.__version__,
    )
    pa.set_cpu_count(1)
    pa.set_io_thread_count(1)
    spec = specs[args.task_id - 1]
    row = execute(spec, args.output.resolve(), catalogue, provenance, retry=True)
    print(
        json.dumps(
            {
                key: row.get(key)
                for key in ("run_id", "scenario_seed", "status", "attempt", "output")
            }
        ),
        flush=True,
    )
    if row["status"] != "complete":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
