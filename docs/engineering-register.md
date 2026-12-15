# Verification and known limitations

## Correctness coverage

| Subsystem | Regression coverage |
| --- | --- |
| Event execution | [Calendar](../tests/test_event_calendar.py), [lifecycle](../tests/test_des_lifecycle.py) and [traversal](../tests/test_des_traversal.py) fixtures cover same-time ordering, retired versus unallocated identities, invalidated completions and endpoint tolerances. Trajectory generations remain distinct across logical parking. |
| Geometry and physical execution | [Collision](../tests/test_collision.py), [nominal execution](../tests/test_nominal_robot_execution.py) and [dock parking](../tests/test_dock_parking.py) fixtures cover continuous separation, forecast boundaries, resource ownership and egress. Protected traversals extend beyond checkpoints to a departure vertex. |
| Stochastic inputs | [Random stream](../tests/test_random_streams.py), [workforce generation](../tests/test_pedestrian_trips.py) and [pedestrian execution](../tests/test_pedestrian_execution.py) fixtures cover stream isolation, finite workforce conservation, timetable boundaries, thinning and stale behavioral deadlines. |
| Information and planning | [Information](../tests/test_information.py), [forecast integration](../tests/test_planning_integration.py), [centralized](../tests/test_centralized.py) and [decentralized](../tests/test_decentralized_verification.py) fixtures cover delivered snapshots, asynchronous clocks, bounded proposals, access forecasting and yielding. |
| Recording and experiments | [Persistence](../tests/test_persistence.py), [experiment](../tests/test_experiment.py) and [campaign analysis](../tests/test_p4_production_analysis.py) fixtures cover schema and completion handling, identity, paired contrasts and reuse of completed runs. See [runtime verification](runtime.md#runtime-verification) and [reproduction](reproduction.md) for measured integration results. |

Use `make verify` for the development quality gates. The
[benchmark workloads](../benchmarks) cover the event calendar, stochastic
generation, trajectory arithmetic, recording, route lookup and planner evaluation.
They measure execution wall time and, where reported, memory. For example,
`uv run --locked python benchmarks/planning.py CATALOGUE --repetitions 20`
evaluates route and planning primitives using a compatible catalogue. Controlled
5-, 10- and 20-robot planner workloads characterize candidate evaluation in their
fixtures. They do not establish a production fleet size bound. Stale heap entries,
all-entity sensing scans and dense route-conflict relationships can increase work.

## Operational and modeling limits

- Configuration and cost coefficients are synthetic. The workforce timetable, behavioral
  parameters, service laws and job economics need empirical calibration before
  use for facility prediction. The event model has no calibrated computation
  latency for optimization. Communication latency is modeled independently.
- Instantaneous braking and sensed constant-velocity forecasts limit what the
  stop controller can establish. A pedestrian can approach a stationary robot.
  Near exact tangency, one known forward/reverse root discrepancy is covered by
  bounded exit bracketing and a regression fixture.
- A stationary dock-egress guard catches a class of conflicting approaches. A
  moving robot can become an obstruction after another robot has been admitted.
  A recorded Receiving dock cycle reproduced this sequence. A second
  outcome-selected dock failure occurred in both nominal and no-trips runs.
  Neither architecture guarantees safety, deadlock freedom or productive liveness.
- Forecasts approximate future merges, logical parking and downstream queueing.
  Protected motion, delayed observations and bounded candidate sets limit the
  decisions an optimizer can exercise. Horizon continuation counts remaining
  work without establishing that a blocked robot will resume.
- Completion, economic cost and physical blockage are distinct measurements.
  Valid fixed-horizon runs can end with blocked robots and unfinished orders.
  [The analysis notes](../analysis/P4_PRODUCTION_ANALYSIS.md) define the diagnostics
  and their limits.

Detailed implementation reviews and developmental fixtures are retained in Git
history at revision `c3c11de8edbb7a70587cc6dc11ab498b6d6af940`. Scientific campaign
inputs and provenance are pinned separately in the manuscript bundle.
