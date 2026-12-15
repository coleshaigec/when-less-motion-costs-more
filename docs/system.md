# System and simulation

The [workday entrypoint](../src/autonomy_at_scale/centralized_scenario.py) composes
the facility, event engine, traffic generation, production, planners, authoritative
fleet execution and recorder. Both planning architectures submit bounded proposals
to the same execution layer. The [information transport](information-architecture.md)
delivers detached observations. The routing catalogue is a facility-validated NPZ
shared by planning and production distance queries.

## Facility and resources

<img src="assets/facility-schematic.png" width="600" alt="Geometry of the simulated industrial facility showing robot and pedestrian routes and shared resources.">

The synthetic facility measures 60 m × 100 m. Its separate directed robot and
pedestrian graphs share space at crossings. The robot graph connects Receiving,
Dispatch, areas A–D, parking buffers, and a perimeter bypass. Dock approaches,
crossing commitments and the narrow passage impose geometric or capacity
constraints on movement. The study uses six production resources at dock
vertices, including those at Receiving and Dispatch. The canonical geometry is
defined in [facility.py](../src/autonomy_at_scale/facility.py).
[Facility tests](../tests/test_facility.py) check connectivity, dimensions and
named resources. [Robot execution](models/robot-execution.md) describes the
separate resource and physical admission checks.

## Event and motion semantics

The [event calendar](../src/autonomy_at_scale/event_calendar.py) orders events by
represented time, precedence and insertion sequence. The
[engine](../src/autonomy_at_scale/des.py) owns mutable physical state,
lifecycle, resource ownership and simulated time. Its phases put physical and
operational transitions before information delivery and planner decisions at
the same timestamp. It processes events at the inclusive workday horizon.
Retired pedestrian IDs, superseded trajectory generations and stale control
tokens prevent obsolete events from applying a transition. Motion is evaluated
analytically on piecewise-linear segments. The engine closes each realized
interval once when it is replaced, retired or clipped at the horizon.
[Calendar tests](../tests/test_event_calendar.py) and
[lifecycle tests](../tests/test_des_lifecycle.py) exercise ordering and cancellation.

## Persistence, telemetry and replay

The [recorder](../src/autonomy_at_scale/persistence.py) writes schema-versioned
Parquet batches and an atomic completion marker after successful finalization.
The workday writes eight tables covering trajectories, buffer membership,
contact episodes, passage violations, workforce, communication, execution
and production. The JSON records identify the run, facility and configuration
and summarize scientific outcomes. Recorded trajectories describe actual
external motion, including stationary intervals. Logical parking uses buffer
membership and does not imply that a robot has an external position.

[Replay](../src/autonomy_at_scale/recorded_scenario.py) reconstructs poses and
membership at requested times. [Rendering](../src/autonomy_at_scale/render_run.py)
and [analysis](../analysis/experiment1.py) consume completed artifacts offline.
A trajectory ending at the horizon by itself cannot distinguish continued
external presence from an exact-horizon departure. Contact rows use protective
separation thresholds, and trajectory rows carry no route-edge identity.
The [recording tests](../tests/test_des_recording.py) and
[replay tests](../tests/test_recorded_scenario.py) cover interval reconstruction,
buffer transitions and the artifact boundary.
