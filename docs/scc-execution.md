# Cluster execution

The archived manuscript campaign ran on Boston University's Shared Computing
Cluster using Grid Engine arrays. Its three waves, each of 112 prescribed
realizations, used one slot per task and a concurrency limit of 12 per array.
[Campaign accounting](reproduction.md#retained-campaign-accounting) reports
measured execution times and storage.

The [cluster adapter](../scripts/scc) is separate from the public runtime and
requires the site's scheduler, allocation and Singularity environment.

| Script | Role |
| --- | --- |
| `stage-input.sh` | Makes a standalone input directory containing the manifest, catalogue, adapter and input hash ledger. |
| `convert-image.sh` | Verifies a transferred Docker archive and converts it to a pinned Singularity image. |
| `submit-array.sh` | Checks the image digest and submits the Grid Engine array with one task per manifest row and the selected concurrency and wall limit. |
| `run-array.sh`, `array-task.py` | Select the one-based `SGE_TASK_ID` manifest row, verify pinned inputs and execute one run with single-thread numerical libraries. |
| `validate-production.py` | Checks returned campaign artifacts against manifests and expected identities. |

Use the original revision, input hashes and image provenance for a scientific
rerun. Keep inputs read-only and use a separate output root for a changed
environment. The run identity incorporates the resolved specification and
source, catalogue, singularity image and adapter digests. The scheduler log
records the execution host independently of run identity. Compatible completed
runs are reused. A retry of a failed or interrupted run creates another
numbered attempt.

A 300-second SCC regression smoke completed in one slot with scheduler exit
status 0 and eight seconds of recorded scheduler wall time. Local adapter
tests exercised manifest mapping, pinned-input rejection, completed-run reuse
and interrupted-run retry. The retained records establish the completed
production campaign. Cross-node resumption was not independently tested.
