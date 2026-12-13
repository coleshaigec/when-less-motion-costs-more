# P4 production evidence extraction

This package analyzes the 336 completed P4 production realizations offline. It
does not run simulation code, alter retrieved campaign artifacts, remove
operationally impaired realizations, or make experimental superiority claims.
The machine-readable batch uses the immutable campaign, experiment, and wave
manifests, excludes the two smoke runs, and points to the retrieved telemetry.

## Estimands and accounting

For each matched replication and condition, the architectural difference is
`D - C`; positive values are in the direction favoring centralized planning.
Means, sample SDs (`ddof=1`), SEs, medians, extrema, and sign counts are
computed from the replication-level differences. Experiment 1 interactions
are `d(nominal) - d(no-trips)`. Experiment 2 interactions are
`d(rush) - d(ordinary-only reference)`. Each interaction has 12 replication
observations. Cost components use the same paired construction and are checked
to sum to the total-cost contrast.

The existing offline `experiment1.reconstruct` utility independently rebuilds
holding, capped lateness, motion costs, event-based WIP/backlog areas,
station processing and queue occupancy, robot moving time, loaded intervals,
and shared-region pedestrian exposure. Its event/trajectory results are
compared with the authoritative run totals. Production conservation includes
initial WIP; transport conservation includes initial transport requests.
Unfinished orders and their accrued holding/lateness remain in all totals.

Rush assignments are reconstructed from the versioned order-keyed stream.
Initial orders are ordinary. A rush-class performance statistic is null when
that run contains no rush orders; it is not represented as a zero-performance
observation. Holding and lateness class costs include terminal unfinished
orders. Unloaded motion is not attributed to individual orders.

The matching ledger compares shared intrinsic service samples by job, step,
and phase. Under the processing-load treatment, only operation samples are
normalized by the configured mean multiplier; pickup/drop-off handling remains
on its unchanged scale. Shared and treatment-specific service starts are
counted separately because the set of starts can change endogenously.

Temporal output uses a common 60-second grid, with exact event-boundary
accounting underneath. Experiment 1 nominal-minus-no-trips trajectories are
summarized across replications. Existing coffee-out, lunch-out, and return
windows include the specified 600-second descriptive follow-up. These
phase-aligned contrasts describe accumulated treatment differences; they do
not identify separate causal effects of individual surges.

## Operational measurements and limitations

Pedestrian waits are reconstructed from explicitly pedestrian-attributed
stop/resume transitions and reconciled to the run total. Resource-blocked
totals are taken directly from the arbiter summary. Temporal blocked intervals
are emitted only when reconstructed denied/admitted transitions reconcile
per robot to that authoritative total. These categories can overlap and are
not an exhaustive robot-time partition.

The cycle ledger contains detection snapshots, not stable cycle identities or
complete resolution histories. Detection age is reported only when a snapshot
contains an onset. A cycle detection is not treated as proof of irrecoverable
deadlock. Communication `available - generated` is delivery delay, not
decision-time information age. Trajectory records do not retain route-edge
identity, so primary-corridor/bypass use is not inferred geometrically.
Per-order motion costs and a mutually exclusive idle/block/wait/parking
partition are unavailable.

Source recovery records the implementation as written. The six external flow
templates each carry one transport leg and one operation at that flow's
destination. The workload helper assigns one-sixth of stationary-mean arrivals
to each destination and computes offered load per station (one resource each),
not a single aggregate utilization. The exact facility source contains six
such station resources; if another commissioning document specifies four,
that discrepancy is surfaced for researcher adjudication rather than silently
normalized.

## Outputs

- `batch.json`: validated records, effective specs, result summaries, and
  telemetry paths.
- `run-metrics.csv` / `run-metrics.parquet`: one row per realization.
- `architectural-pairs.csv` and `paired-condition-summaries.csv`: paired
  replication rows and condition-level statistics.
- `interaction-contrasts.csv` / `interaction-summaries.csv`: 48 pedestrian
  and 36 urgency contrasts.
- `condition-summaries.csv`: architecture-specific condition summaries,
  including absolute costs and available operational metrics.
- `temporal-trajectories.parquet`, `temporal-condition-summaries.parquet`,
  `temporal-interaction-differences.parquet`, and
  `temporal-interaction-summaries.parquet`: run-level and summarized
  time-series evidence.
- `phase-windows.csv` / `phase-window-difference-summaries.csv`: schedule
  endpoints and follow-up observations.
- `urgency-class-metrics.csv`: order-class outcomes and costs.
- `operational-episodes.csv` / `persistent-cycle-detections.csv`: supported
  cycle, contact, passage, parking, pedestrian-wait, and reconciled blocked
  episode evidence.
- `architecture-pairing-verification.json` and
  `architecture-exogenous-pairing.csv`: existing architecture-pair checks and
  cross-condition exogenous/service matching.
- `scientific-specification.json` / `.csv`,
  `measurement-availability.csv`, and `campaign-provenance.json`: source
  recovery, availability, and immutable campaign pins.
- Nine preliminary figure pairs (`.png` and `.pdf`) and
  `preliminary-figure-data.csv`.
- `verification.json`, `analysis-run.json`, and `analysis-summary.json`.
- `figure-generation-status.json`: explicitly records optional plotting success
  or a plotting exception without invalidating the primary tables.

The campaign's source revision, source digest, catalogue digest, dependency
lock, submitted image checksum, and manifest checksums are recorded separately
from the current analysis revision. The current checkout is newer than the
campaign source snapshot; no scientific source files are edited by this
analysis package.

## Reproduction commands

From the repository root, run the deterministic analytical tests:

```bash
docker run --rm --platform linux/amd64 --network none --read-only \
  --tmpfs /tmp:rw,nosuid,nodev,size=128m \
  -v "$PWD:/audit:ro" -w /audit \
  -e PYTHONDONTWRITEBYTECODE=1 \
  -e MPLCONFIGDIR=/tmp/matplotlib \
  -e XDG_CACHE_HOME=/tmp/cache \
  -e P4_ANALYSIS_IMAGE_ID=sha256:06733fdab6ade6cbee45a987d6254631f55c73abec3a211938e5a27d9bd825d7 \
  -e PYTHONPATH=/audit/src:/audit/analysis \
  me570:p4-production \
  /opt/venv/bin/python -m pytest -p no:cacheprovider -q \
  tests/test_p4_production_analysis.py
```

Generate the separate evidence package without writing to the raw campaign:

```bash
docker run --rm --platform linux/amd64 --network none --read-only \
  --tmpfs /tmp:rw,nosuid,nodev,size=128m \
  -v "$PWD:/audit:ro" \
  -v "$PWD/outputs/p4-production:/out:rw" \
  -w /audit \
  -e PYTHONDONTWRITEBYTECODE=1 \
  -e MPLCONFIGDIR=/tmp/matplotlib \
  -e XDG_CACHE_HOME=/tmp/cache \
  -e P4_ANALYSIS_IMAGE_ID=sha256:06733fdab6ade6cbee45a987d6254631f55c73abec3a211938e5a27d9bd825d7 \
  -e PYTHONPATH=/audit/src:/audit/analysis \
  me570:p4-production \
  /opt/venv/bin/python analysis/p4_production.py \
  --campaign-root /audit/outputs/p4-production \
  --output /out/analysis
```

The host supplies the already-verified image ID as metadata; the container
does not require a Docker socket. The command refuses to overwrite an existing
analysis output directory. It checkpoints per-run derived records under
`analysis.partial/per-realization/`, atomically updates
`analysis.partial/analysis-status.json`, and resumes from validated
checkpoints after an interruption. Partial packages are marked
`incomplete_unverified`; they are not accepted as final evidence.
Per-run JSON checkpoints include metric, temporal, class, operational episode,
and matching inputs; `analysis.partial/` remains in place after an exception.
`analysis-run.json` records the execution environment, wall/CPU time,
throughput, peak RSS, and output size. The extraction retains one run's
telemetry as its transient working set and writes only derived evidence.
