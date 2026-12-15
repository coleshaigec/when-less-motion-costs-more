# Experimental methodology

The frozen campaign compares centralized (C) and decentralized (D) economic
coordination under a common facility, production model, physical arbiter and
cost objective. Each realization runs to the inclusive 28,800-second horizon.
The two experiments contain 336 completed realizations and 168 architectural
pairs, with 12 matched replications per treatment cell.

| Experiment | Operating grid | Matched interaction |
| --- | --- | --- |
| Demand and pedestrians | Arrival multiplier 0.5, 1.0, 1.5 or 2.0, crossed with nominal traffic or no trips | (D − C) nominal minus (D − C) no trips |
| Offered processing load and urgency | Nominal per-station offered loads 0.30, 0.60 or 0.85, crossed with ordinary-only or 10% rush probability | (D − C) rush minus (D − C) ordinary-only |

The six external flow templates rotate by arrival ordinal. Each contains one
transport leg and one operation at its destination. Their flow sequence is Receiving → D → A → C →
Dispatch → B → Receiving, with each arrow denoting a distinct template between
dock 2 vertices. The order arrival process is a two-state Markov-modulated
Poisson process with conditional rates `1/250` and `1/150` per second before
demand scaling. Nominal offered processing load uses the stationary mean
arrival rate, one-sixth flow share and mean processing time per station. The
urgency experiment scales the nominal 12-second processing mean while keeping
pickup and drop-off handling unchanged. Rush treatment halves the standard
deadline allowance for selected external orders. Initial jobs are ordinary.

The balanced initial state has three orders and two transport requests, five
logically parked robots and a finite workforce. No-trips retains the workforce
initialization and timetable with zero departure hazards. This contrast covers
pedestrian activity over the shift. It cannot isolate the effect of a
particular scheduled surge.

## Matching and estimands

A named stream derives the scenario seed from the root seed and replication
ID. Architecture and treatment are excluded from that derivation. Within an
operating condition, the matched architectures see the same realized exogenous
inputs. When a treatment changes the arrival rate, the realized arrival times
and counts can change. Service draws are keyed by job, step and service phase,
so architectures can see different sets of service starts while corresponding
starts retain their common intrinsic draws. The same communication law applies
to delayed channels. The architectures generate different messages.

For each condition the primary estimate is the arithmetic mean of paired
total expenditure differences, D − C, with the sample standard deviation
divided by the square root of 12 for the reported standard error. Positive
values favor C on expenditure. Interaction contrasts use the same replication
in both treatment arms before averaging. The pooled architectural pairs reuse
scenarios across conditions.

Realized expenditure includes holding and lateness accrued by unfinished
orders through the horizon, and actual distance expenditure. The simulator
applies no terminal liquidation or clearance phase. Every completed realization
is retained, including operationally impaired runs. Nominal offered load and
realized station occupancy measure different quantities. A nonoccupied station
can have several causes. The [offline analysis](../analysis/P4_PRODUCTION_ANALYSIS.md)
defines the recorded diagnostics and separates prescribed comparisons from
exploratory case selection, repricing and conditional summaries.

See [reproduction](reproduction.md) for the pinned revision, inputs, figures
and execution requirements.
