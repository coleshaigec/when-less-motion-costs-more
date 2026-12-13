# ME570 execution on BU SCC

The SCC adapter uses Sun Grid Engine and allocates one slot per task. A task
uses the one-based `SGE_TASK_ID` to select a single RunSpec and calls the
existing experiment executor in one process. Native numerical libraries and
PyArrow use one thread. The ME570 image carries Python 3.12 and the dependencies
from `uv.lock`, including the scientific source present at image build time.
The EK505 deployment established the private Docker archive transfer and
Singularity conversion procedure on `scc-i01`.

## Prepare and transfer the smoke deployment

Run from the ME570 repository with an authenticated SCC SSH master. Use a new
private deployment directory for each changed image. The smoke manifest
`outputs/scc-closure/smoke.json` copies the decentralized regression RunSpec
and limits the simulated horizon to 300 seconds.

```bash
set -euo pipefail
umask 077
remote=cshaigec@scc1.bu.edu
dest=/projectnb/trialscc/cshaigec/me570-dock-egress-smoke01
opts=(-o BatchMode=yes -o ControlMaster=no -o "ControlPath=$HOME/.ssh/control/%C" -o ProxyCommand=false)
base=outputs/scc-closure/deployment
image=me570:scc-dock-egress
mkdir -p "$base"
docker build --platform linux/amd64 -t "$image" -f Dockerfile .
docker image inspect "$image" --format '{{.Architecture}} {{.Id}}' > "$base/docker-id.txt"
grep -q '^amd64 ' "$base/docker-id.txt"
docker save -o "$base/image.tar" "$image"
(cd "$base" && shasum -a 256 image.tar > archive.sha256)
git rev-parse HEAD > "$base/source.txt"
git status --short -- src pyproject.toml uv.lock Dockerfile >> "$base/source.txt"
shasum -a 256 src/autonomy_at_scale/*.py uv.lock >> "$base/source.txt"
bash scripts/scc/stage-input.sh outputs/scc-closure/smoke.json \
    outputs/p3.2-catalogue.npz "$base/input" > "$base/input-pin.txt"
docker run --rm --network none --platform linux/amd64 \
    -v "$PWD/$base/input:/input:ro" "$image" \
    /opt/venv/bin/python /input/array-task.py validate /input/manifest.json
ssh "${opts[@]}" "$remote" "umask 077 && mkdir '$dest' && mkdir '$dest/output'"
scp "${opts[@]}" -pr "$base/input" "$base/"{image.tar,archive.sha256,source.txt,docker-id.txt} \
    scripts/scc/{convert-image,submit-array}.sh "$remote:$dest/"
ssh "${opts[@]}" "$remote" "cd '$dest/input' && sha256sum -c inputs.sha256 && chmod a-w ."
ssh "${opts[@]}" "$remote" \
    "ssh -o BatchMode=yes -o StrictHostKeyChecking=yes scc-i01 bash '$dest/convert-image.sh' '$dest' /scratch"
```

Submit only the single smoke row. Save the numeric job ID from the
`qsub -terse` output. After it leaves `qstat`, verify `qacct` reports an
execution hostname, one slot, `failed 0`, and `exit_status 0`. The log and
result status provide the selected task, seed, run identity, and completion
evidence.

```bash
pin=$(cut -d' ' -f1 "$base/input-pin.txt")
ssh "${opts[@]}" "$remote" \
    "PROJECT=trialscc bash '$dest/submit-array.sh' '$dest' '$dest/input' '$dest/output' 1 00:05:00 '$pin'" \
    | tee "$base/submission.txt"
job=$(tail -1 "$base/submission.txt" | cut -d. -f1)
ssh "${opts[@]}" "$remote" "qstat -u cshaigec"
ssh "${opts[@]}" "$remote" "qacct -j '$job'" | tee "$base/qacct.txt"
scp "${opts[@]}" -pr "$remote:$dest/output" "$remote:$dest/image.sha256" "$base/"
```

The submit script checks the SIF digest before `qsub`. Keep the SIF,
its checksum, and staged inputs in the private release directory with write
permission removed from their files. Tasks mount the inputs read-only and
check the submitted manifest, catalogue and adapter hashes. The executor
stores the resolved configuration and scenario seed with each run. Run
identity includes the RunSpec, scientific source, catalogue, SIF and adapter
digests. The compute host and kernel go in the scheduler log, so moving a
task to another compatible node preserves its output directory. A completed
run is reused through its completion marker. A failed or interrupted run
gets a new numbered attempt under the same identity. Use the same release,
input and output root for retries, and wait for any prior task for that
RunSpec to leave the queue.

Final production requires the researcher's approval of the final manifest and
a commit of the corrected scientific source. Build a fresh image from that
commit and repeat the checksummed staging process with the approved inputs.

## Verified smoke deployment

The private deployment is `/projectnb/trialscc/cshaigec/me570-dock-egress-smoke01`.
SGE job `9234618`, task `1`, ran on `scc-wg4.scc.bu.edu` with one slot.
Accounting recorded `failed 0`, `exit_status 0` and 8 wall-clock seconds.
Run `d-1f38d76d7b6eff308a9ca942` completed the 300-second horizon with
scenario seed `16956369216783012111`. The retrieved artifact's effective
configuration matches its run status, and the scientific source and
catalogue hashes match the initial local replay. The SCC smoke preceded the
telemetry-only repair that bounded cycle snapshots and enabled the complete
local workday. The updated AMD64 image was rebuilt locally as
`me570:scc-dock-egress-bounded`. The private SCC smoke image remains available
for reproducing the recorded smoke. Evidence is under
`outputs/scc-closure/deployment/` in `qacct.txt`, the task log,
`smoke-verification.txt` and the run artifacts.

The SCC smoke image passed 45 targeted tests locally on Linux AMD64. The
rebuilt image passed both affected fixtures and replayed the same 300-second
smoke locally. Its source hash matches the completed workdays, and the
effective configuration, job counts, fleet and cost summaries match the
SCC smoke. Local adapter checks verified
manifest bounds and mapping, distinct artifacts and matched seeds, rejection
of changes to the pinned manifest and catalogue, completed-run reuse and
interrupted-run retry. Multi-task scheduling and cross-node resumption remain
unverified on SCC.
