# Experiment 1 commissioning model

## Scope and experimental unit

A run executes one fixed policy \(a\in\{C,D\}\) on the accepted
geometry and common physical, stochastic production, and economic
kernels. The scientific comparison at a common condition \(z\) is
\[
\Delta(z)=\mathbb E[\mathcal C_{D,T}(z)]-\mathbb E[\mathcal C_{C,T}(z)],
\qquad T=28800\ \mathrm{s}.
\]
For replication \(i\), \(d_i=\mathcal C_{D,T,i}-\mathcal C_{C,T,i}\).
The pilot records \(\bar d\), sample standard deviation and
\(s_d/\sqrt n\) separately by condition. Positive differences favor C.
These two implementations are the experimental treatments. This
commissioning does not define production utilization or slack and
does not establish a broad theoretical architectural ranking.

## Condition, initialization and time

The nominal two-state production MMPP starts in state 0 with modulation
rates \(1/600\) and \(1/900\ \mathrm{s}^{-1}\). In a condition with demand
factor \(\alpha\) its conditional arrival rates are
\[
(\lambda_0,\lambda_1)=\alpha(1/250,1/150)\ \mathrm{s}^{-1}.
\]
The accepted six synthetic cross-facility flow templates rotate by
arrival ordinal. Processing and handling retain Erlang parameters
(shape 2, rate \(1/6\) and \(1\,\mathrm{s}^{-1}\), respectively).
Parking retains the common provisional Erlang fixture parameters
(shape 2, rate \(2\,\mathrm{s}^{-1}\)). The standard deadline is release
plus twice the common nominal work estimate. The harness exposes an
optional order-keyed rush probability and multiplicative allowance
compression. All pilot conditions used the developmental baseline
with probability 0 and factor 1, since no numerical rush setting was
recovered as approved. This does not commission Experiment 2.

Balanced initial WIP has three order releases at time 0 in stable ID
order. Order 0 starts with transport Receiving dock 2 → D dock 2, then
one D operation. Order 1 starts with C dock 2 → Dispatch dock 2, then
one Dispatch operation. Order 2 starts with one B dock 2 operation.
Thus \(W(0)=3\) and \(Q(0)=2\) after the common initialization events.
There are no preassigned robots, pre-sampled active handling or prior
charges. Five robots are logically parked at B1–B5. Initially 5 workers
are in the break room and 43 at the staff entrance. Release, material
and assignment use normal authoritative semantics. A job enters the
appropriate FIFO processing queue through its production operation.

The nominal condition uses the unchanged workday, pedestrian timetable
and model laws. The optional no-trips reference runs the same workforce
initialization and timetable with every departure hazard set to zero.
It measures the contrast to no pedestrian physical activity over the
whole shift, not the marginal effect of scheduled surges alone. An
ordinary-activity reference without surges is not implemented pending
approval of what worker movement and occupancy should remain. Erlang
mean and shape are configurable. The same nominal 1 s mean and shape
2 apply to delayed paths; the accepted difference in C and D information
availability is preserved.

The DES dispatches events at exactly \(T\) under its existing priority
order and finalizes after them. Events strictly beyond \(T\) never
contribute. Time integrals are over \([0,T]\), with boundary instants
having zero duration. Reports count completed events at \(T\) and list
remaining work with authoritative unfinished records. There is no
clearance phase, terminal penalty or inventory liquidation.

## Pairing and reproducibility

The scenario seed is one PCG64 raw word initialized by the versioned
named stream (master seed, experiment.scenario.v1, replication).
Neither architecture nor demand multiplier enters that derivation.
Production modulation, arrival innovations, workforce candidate
and choice streams and trip-identity physical innovations remain
separate. A conditional rate change can change the number and timing
of arrivals, so the identical realized stream claim is within an
operating condition. The same external arrival ordinal determines
the common flow template and job ID after initialization.

An intrinsic service sample is keyed by scenario seed, service phase,
job ID and step. Starting a job late, or never starting it, changes the
observed subset of durations but cannot change the common sample for
a corresponding entity. Departure, robot service starts, reservations,
backlogs and architecture-specific message sequences remain endogenous.
Communication uses the same law and accepted channel/sequence keyed
streams; differences in message formation do not imply cross-architecture
identity or meaningful correspondence. In the pilot, per-pair arrival
rows, workforce rows and realized exogenous pedestrian trajectories were
checked exactly, as were service requirements for matching started
phases. Nonmatching service starts are counted separately.

The batch manifest stores run specs. Run identity hashes its canonical
serialized effective factor tuple and software/catalogue provenance
(source digest, catalogue digest and execution environment). Each
telemetry directory has its normal immutable manifest and full effective
configuration. Each attempt stores state, runtime and run provenance.
The Unix lock prevents concurrent execution of one identity. A complete
compatible attempt is reused only with its completion marker present.
Failed or interrupted attempts are listed and retained. Explicit retry
creates a new attempt directory. Paired aggregation never uses a failed
or incomplete realization. The failure record carries an exception trace
and any available partial artifacts remain under its attempt path.

## Accounting and offline metric reconstruction

The primary outcome is holding plus capped lateness plus actual-motion
cost plus already approved impulses (zero in this fixture). For a job
held throughout a deadline-stable interval \([a,b]\), holding is
\(h_j(b-a)\) and lateness is the increment of the common capped
exponential primitive on positive lateness. Executed distance integrates
speed along actual segments; it is multiplied by \(\eta=0.5\).
The offline prefix trajectories reconstruct these sums from release,
revision, completion and trajectory records and check each component
against the terminal authoritative total. The one-minute presentation
samples are insufficient for exact exposure durations on their own;
all accumulated states and areas use event boundaries or exact
piecewise-linear segments.

For production, \(W(t)=W(0)+A(t)-D(t)\), with completion and arrival
defined at the order level; separately \(Q(t)=Q(0)+R(t)-F(t)\) counts
transport request release and completion. Reassignment preserves a
request's identity. The average count is the count-time integral divided
by horizon. Processing time is the union of the workstation's
nonpreemptive active service intervals within the horizon (one
processing resource per station). Queue order-seconds sum intervals
from ready time to service start, using recorded wait durations; a
terminal unstarted operation extends the appropriate release/previous
completion-to-horizon interval. Nonprocessing is the complement.
The model does not classify workstation nonprocessing into starved and
blocked modes. No ratio of arrivals to outputs is labelled utilization.

Robot movement uses actual nonzero-speed segments. Loaded moving time
is the intersection with the actual pickup-complete to dropoff-complete
interval; unloaded moving time is the complement within moving time.
Handling intervals come from service-start and completion records.
Arbiter blocked time and pedestrian waiting use existing authoritative
diagnostics, which can represent different intervals. The offline reports
do not create an exhaustive mutually exclusive idle/blocked/stopped/
parking classification. Reservation events, trajectories and service
records remain available for future analysis. Pedestrian shared-region
exposure reported by the offline analysis is the sum of centre-point
time inside the union of configured crossing polygons, not the control
system's protective disk exposure. Robot interventions are attributed
to pedestrians only when recorded that way. Disturbance windows are
the existing outbound and return schedule stages with an additional
600 s descriptive follow-up. Those windows do not define a causal
effect in the absence of approved comparison conditions.

## Reproduce

Use the manifest shipped with the review archive and a compatible
offline route catalogue. Run via the experiment module, with a Unix
output filesystem and optional independent worker processes. Offline
extraction takes the batch JSON and writes CSV/JSON and PNG exhibits.
The review report records the exact commands and tested operating
conditions. A final experimental grid, reference, replication count,
utilization definition and confirmatory statistical method remain for
researcher approval.

The subsequent production-template audit, policy-independent offered-load
calculations, processing-service scaling, order-keyed rush pilot, fixed-horizon
outcomes and bottleneck diagnosis are documented in
[P4.1b regime calibration](../p4.1b.md). That calibration retains the
distinction between offered demand and realized activity and does not define
production utilization or production slack.
