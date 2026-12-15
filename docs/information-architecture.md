# Information architecture

The shared transport delivers immutable observations within the discrete-event
engine. The centralized and decentralized controllers register different
channels. Neither controller can inspect pending messages or the future
event calendar through its planner interface.

| Information or authority | Centralized planner | Decentralized robot |
| --- | --- | --- |
| Production operations and available requests | Ideal-latency ERP notifications and central request access | Delayed ERP notifications, delivered request IDs and own assignment |
| Robot reports | Delayed pose and execution reports | Immediate own execution state, delayed peer reports and local sensing |
| Physical completion | Delayed transactions | Immediate own execution notices and delayed completion transactions |
| Observability of pedestrians | Crossing-delay estimates from delivered reports | Local sensed pedestrians and local crossing-delay estimates |
| Assignment authority | Fleet assignments and eligible pre-pickup transfers | Claims and route proposals for itself |
| Physical resource ownership | Common execution arbiter | Common execution arbiter |

The nominal delayed channel has Erlang shape 2 and mean one simulated second.
The source producers and channels are wired in
[centralized.py](../src/autonomy_at_scale/centralized.py) and
[decentralized.py](../src/autonomy_at_scale/decentralized.py). Observations
support a deterministic forecast over available state. Future stochastic
arrivals, hidden regimes and sampled future service or clearance times are
outside the planning interface. A delayed observation confers no physical
permission.

## Implemented mathematical semantics

For a message \(m\) published at DES time \(s_m\),
\[
a_m=s_m+\delta_m,\qquad
\delta_m\sim\operatorname{Erlang}(k_c,k_c/\mu_c),\qquad
\mathbb E[\delta_m]=\mu_c,\quad
\operatorname{Var}[\delta_m]=\mu_c^2/k_c.
\]
The second Erlang argument is a rate. The shape is a positive integer and
the mean finite and strictly positive. IdealLatency explicitly sets
\(\delta_m=0\), without a variate draw. A sampled positive latency that cannot advance binary64 time is
rejected rather than silently made immediate.

The message value is a plain immutable snapshot of authorized data at \(s_m\):
scalar values, tuples recursively constructed from sequences, and read-only
string-keyed mappings over recursively copied values. Objects and simulator
references are outside the payload contract. The source sequence \(j_m\)
increases only for successfully enqueued messages on that source–recipient–stream
channel. A recipient cannot infer other channel publications from sequence gaps. For a recipient \(i\)
and source–stream pair \(q\), define \(\mathcal D_{iq}(t)\) as deliveries
actually processed before capture at time \(t\). If this set is nonempty,
the replaceable state is
\[
m^*=\arg\max_{m\in\mathcal D_{iq}(t)}(s_m,j_m),\qquad
s_{iq}(t)=s_{m^*},\qquad \Delta_{iq}(t)=t-s_{iq}(t).
\]
The comparison is lexicographic. Missing state and undefined age are both
represented by None. Capture freezes both the data and the common DES time.
A later delivery cannot alter an earlier capture.

For transactional channels, each published envelope is appended to the
recipient's inbox upon processing its delivery, independently of generation
order. The trusted integration transfers delivered notifications once with
take_transactions and may pass the immutable batch into a future decision.
No historical set is required because the calendar schedules each accepted
publication once. Pending and delivered-unconsumed transactions reserve a slot
per recipient until transfer. The configurable default of 1,024 is a software
retention bound, not a calibrated channel property. Exhaustion raises before
accepting the publication or consuming a random draw. The invoking integration
must handle backpressure explicitly. There is no modeled drop, retry or
blocking policy. The replaceable cache stores at most one envelope per
registered state channel, and future envelopes live in the calendar.
External owners can retain captured views or consumed batches at their discretion.

## Calendar, randomness and recording

Phase 40 delivers information after exogenous physical events at phase 20 and
operational events at phase 30 and before phase-50 decisions. Within a phase, the calendar
orders by insertion sequence. A zero-delay publication at the current timestamp
uses \(\max(40,p)\) for the current phase \(p\), so a later phase can publish
without rewinding the calendar. An already queued same-phase query can run before
the new delivery, and the source event cannot read it as delivered until the
calendar processes it. A message beyond the inclusive horizon remains pending.
The accounting invariant is \(N_{\rm pending}=N_{\rm generated}-N_{\rm delivered}\).
Stale replaceable state increments a delivery and a stale-state counter.

Each configured nonzero-latency channel owns a versioned named generator derived
with make_rng from an explicitly supplied communication seed. The name is the
prefix communication.latency: followed by Python json.dumps of the ordered
[source, recipient, stream] triple with ensure_ascii=True and default separators.
The encoding distinguishes the three identifiers unambiguously. It consumes
no physical subsystem RNG. The isolated channel generator draws the next
latency in that channel's publication order.

The public trusted operations are InformationTransport.publish,
InformationTransport.capture and InformationTransport.take_transactions.
The decision-maker receives only the detached RecipientObservations value
and an authorized immutable transaction batch where applicable. It cannot access
pending envelopes, RNGs, event-calendar entries, other recipients' state,
or the authoritative DES. Physical source projection remains a trusted
boundary. A trusted producer must supply only permissioned fields.

The optional communication Parquet v1 table uses the existing bounded writer
and completion protocol. It records string source, recipient, stream, kind and
observation, int64 source sequence, and float64 generated and available seconds.
Rows are generated, delivered or delivered_stale in processing order.
The table includes scheduled availability of undelivered messages for offline
accounting and carries no payload. The table is not a planner interface.
A recorder failure aborts execution and prevents successful finalization.
