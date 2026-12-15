# Experiment orchestration and manuscript reproduction

The [Docker quick start](../README.md#quick-start) runs a short animation. The
commands below serve scientific runs, offline analysis, and manuscript reproduction.
The container targets use an already pulled or built runtime, accept `IMAGE`, and
run offline with the host user's UID and GID. See [runtime access](runtime.md).

## Scientific smoke and experiment execution

Use the extracted manuscript bundle to run the original two smoke specifications.
They exercise different operating conditions and replications, so a paired
architectural contrast is undefined for this smoke.

```sh
make smoke BUNDLE=/path/to/extracted-bundle OUTPUT=outputs/science-smoke
make status OUTPUT=outputs/science-smoke
```

`make smoke` also accepts a supplied `MANIFEST` and `CATALOGUE` for a two-run
fixture of at most 300 simulated seconds each. Run other intended manifests
by explicitly providing their files and destination.

```sh
make experiment MANIFEST=/path/to/manifest.json CATALOGUE=/path/to/route-catalogue.npz \
    OUTPUT=outputs/my-experiment WORKERS=1
```

The input format is the experiment runner's JSON list of `RunSpec` objects.
Preflight reports the image, input paths, destination, prescribed run count, and
worker count. It validates the specs and catalogue against the runtime before
calling the existing runner. One worker is the default. The runner retains
ownership of pairing, identity, event persistence, and multiprocessing.

An invocation containing all 336 original campaign specs requires
`ACK_FULL_CAMPAIGN=1`, including when the specs are reordered or supplied with
explicit defaults. The workflow has no default full-campaign run. To rerun the
manuscript campaign, use the pinned bundle's scientific environment below.

Repeat a command with the same runtime, inputs, and `OUTPUT` to reuse completed
runs. Pass `RETRY=1` to allow the runner to make a new numbered attempt for a
noncomplete run. The wrapper mounts the output at `/results` consistently, so
recorded paths inside the batch resolve on subsequent invocations. Keep a
separate output directory for each source or execution environment. A matching
batch record from a different environment is rejected to protect its index.

## Status and analysis

`make status OUTPUT=...` reads root run status records and checks completion
markers. It counts observed runs. For archived SCC output, pass the directory
containing the `output-wave*` directories, or the campaign root containing
`scc-results`. The archived smoke directory is outside the production count.
The original manifest supplies the prescribed count for comparison with observed
runs.

Select an existing `batch-*.json` under the container run's `OUTPUT` and use a
fresh destination for the existing [batch analyzer](../analysis/experiment1.py).
For example, with one batch file from the smoke command:

```sh
batch=$(find outputs/science-smoke -maxdepth 1 -name 'batch-*.json' -print)
make analyze OUTPUT=outputs/science-smoke BATCH="$batch" ANALYSIS_OUTPUT=outputs/smoke-analysis
```

Analysis reads run artifacts through the same `/results` mount and writes
`metrics.json`, `runs.csv`, and diagnostic plots. The complete manuscript campaign
uses its separate [archive-layout analysis](../analysis/P4_PRODUCTION_ANALYSIS.md)
and retained telemetry.

## Manuscript figures and pinned experiments

The manuscript reproduction bundle is separate from the repository. No public
download is currently listed in GitHub Releases. With an extracted copy, create the Python
3.12 plotting environment described in the bundle's README. The default
`FIGURE_PYTHON` is `.venv/bin/python` inside the bundle. An absolute path to a
different environment with the same pinned versions is also supported.

```sh
make figures BUNDLE=/path/to/extracted-bundle
```

This calls the bundle's `main_results.py` in that environment and writes beneath
`BUNDLE/figures`. The entrypoint verifies archived numerical inputs. Figure
regeneration uses the archived results without starting the simulator.

### Archive identity and distribution

The retained `ME570-code-submission.zip` is 1,702,147 bytes and contains
121 files. Its SHA-256 is
`c660c79e3973c419df179dc29df30f33892677b7227fb1552d8b45a0d750475d`.
It contains the figure entrypoint, 27 figure definitions, archived numerical
inputs, geometry and plotting code, extraction provenance, and the pinned
simulator, catalogue and manifest files. The original raw campaign telemetry
is separate.

For a public distribution copy, remove private cluster paths and login
identifiers from the campaign provenance note while retaining the research
revision, deployment evidence and scientific input hashes. Preserve the
original archive separately. Verify the bundled input hashes and record a new
size and SHA-256 for the public ZIP. Attach that ZIP and its checksum to the
versioned [GitHub Release](https://github.com/coleshaigec/when-less-motion-costs-more/releases),
then link to the actual asset and record its checksum here.

The bundle's `reproduce/` tree pins scientific revision
`154f4f2fe35b9b9178f0a8e6f08e43f36ed57ff4`, the Python lock, and the original
manifests and catalogue. The original campaign also pinned a Linux AMD64
Singularity image. The current runtime and different numerical backends can
produce different run identities or numerical results. The pinned local
rerun remains available through the bundle's original command:

```sh
cd /path/to/extracted-bundle/reproduce
uv sync --locked --no-dev
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 uv run --locked --no-dev \
    python -m autonomy_at_scale.experiment inputs/campaign.json \
    inputs/route-catalogue.npz results --workers 1 --retry
```

## Retained campaign accounting

The original SCC campaign comprised 336 complete runs of 28,800 simulated
seconds each, or 2,688 simulated operating hours. The [SCC tools](../scripts/scc)
stage and pin inputs and submit one manifest row per Grid Engine task.
The original submission record lists three arrays of 112 tasks, with
`-tc 12` per array and a 30-minute wall limit per task. All 336 retained
production task logs record one slot. These settings describe requested
parallelism. Actual time-varying concurrency was not retained.

| Runs | Count | Sum of per-run wall time (s) | Min (s) | Median (s) | P95 (s) | Max (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| All | 336 | 10,677.28 | 4.65 | 25.06 | 77.74 | 151.83 |
| Centralized | 168 | 3,202.91 | 4.65 | 16.92 | 31.99 | 61.57 |
| Decentralized | 168 | 7,474.37 | 9.28 | 39.62 | 89.07 | 151.83 |

In the retained local archive, the source records are
`outputs/p4-production/scc-results/output-wave*/[cd]-*/status.json` and the
corresponding `logs/me570.o*` files. The table uses the outer
`runtime_seconds` field once per completed run and linearly interpolates P95.
It sums to 2.97 hours across tasks. This measures time spent in the recorded
per-run execution interval. CPU-hours require processor accounting, and elapsed
campaign wall time requires reliable scheduler start/end records spanning the
waves. The retained `deployment/smoke-qacct.txt` is for the smoke array.
Production CPU-hours, queue delay, and campaign elapsed time are unavailable.

The sum of file sizes under the three production output directories is
730,017,670 bytes, of which 723,591,464 bytes are files in run telemetry
directories, including the summaries. These are observed output sizes. The
separate SCC image and deployment files are outside these totals. The
retained `campaign-record.md` and `deployment/wave-submissions.txt` identify the
arrays, launch configuration, and original input and image hashes.

For the demonstration timings and current runtime image size, see
[runtime verification](runtime.md#runtime-verification). The retained local
`outputs/ME570-code-submission-verification.log` records a 42.19-second clean
figure regeneration, including all 27 PDFs and 27 previews.
