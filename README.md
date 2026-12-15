# When Less Motion Costs More: Economic Coordination of Industrial Robot Fleets

[![Verify](https://github.com/coleshaigec/when-less-motion-costs-more/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/coleshaigec/when-less-motion-costs-more/actions/workflows/verify.yml)

When mobile robots share aisles and docks with people and other robots, a short route can still leave a workstation waiting for material. This research platform studies how centralized and decentralized fleet coordination affect production expenditure under changing demand, pedestrian traffic, and deadline pressure.

The platform couples online economic planning with discrete-event simulation. Both architectures share one production and execution model, with trajectories, resource conflicts, and order histories recorded for offline analysis.

<img src="docs/assets/fleet-demo.gif" width="480" alt="A simulated five-robot fleet transports production orders through a facility with pedestrian crossings.">

## Quick start

With Docker and GNU Make, pull the runtime and run the demo. The image supports Linux AMD64 and ARM64, including Linux containers on Docker Desktop. Python 3.12 and FFmpeg are included.

```sh
git clone https://github.com/coleshaigec/when-less-motion-costs-more
cd when-less-motion-costs-more
make pull
make demo-container
```

The [GHCR runtime](https://github.com/coleshaigec/when-less-motion-costs-more/pkgs/container/when-less-motion-costs-more) runs 420 simulated seconds with centralized planning and a fixed seed. Open `fleet.mp4` in the printed host run directory under `outputs/demo/`. The same directory contains `telemetry/central-summary.json` and Parquet telemetry. Set `DEMO_OUTPUT` to change the parent directory.

For native execution with GNU Make, Python 3.12 and `uv`, run `make demo`. A local Docker build is available through `make image`. Both demo targets accept architecture, seed, horizon, output and format overrides. Tags such as `:latest` can move. Pin a published `@sha256:…` index digest with the `IMAGE` override when an exact image is required. [Native setup, overrides, and image references](docs/runtime.md)

## Simulation environment

- **Ongoing production and transport.** Orders arrive throughout a simulated shift. The production model supports routes with workstation operations and transport legs. The study uses six recurring flow templates with one transport leg and one operation per incoming order, Erlang service times, and arrivals from a two-state Markov-modulated Poisson process.
- **Shared industrial space.** The study uses five robots on a directed graph in a synthetic 60 m × 100 m facility with receiving, dispatch, four production areas, parking buffers, a perimeter bypass, crossings, and a narrow passage. Dock access, handling and resource occupancy can delay or stop transport.
- **Pedestrian disturbances.** A finite workforce follows a shift and break schedule on a separate walking graph. Robots yield at shared space, and the simulator records stops, blocked time, contact episodes, and sustained wait-for cycles.

The model assumes piecewise-linear motion, local sensing, and instantaneous braking. The stop controller cannot prevent a pedestrian from approaching a stationary robot. [Facility and simulation](docs/system.md) · [Robot execution](docs/models/robot-execution.md) · [Pedestrian model](docs/models/pedestrian-dynamics.md)

## Architecture and decision authority

```mermaid
flowchart LR
    Scenario["Scenario configuration"] --> Production
    Scenario --> Pedestrians
    Catalogue["Route catalogue"] --> Planner
    subgraph Simulation["Discrete-event simulation"]
        Production["Orders and workstation service"]
        Pedestrians["Pedestrian trips and motion"]
        Fleet["Fleet execution and resource arbitration"]
        Production -->|Transport requests| Fleet
        Fleet -->|Pickup and delivery| Production
        Pedestrians -->|Realized trajectories| Fleet
    end
    Simulation -->|Reports and transactions| Transport["Asynchronous information transport"]
    Transport -->|Delivered observations| Planner["Centralized or per-robot planners"]
    Production -. Immediate ERP view for C .-> Planner
    Fleet -. Own state and local sensing for D .-> Planner
    Planner -->|Assignment proposals and route intentions| Fleet
    Simulation --> Artifacts["Versioned JSON and Parquet"]
    Artifacts --> Offline["Offline analysis and replay"]
```

Both architectures use the same economic objective to compare restricted route and sequencing alternatives. It accounts for projected order holding cost, lateness penalties with a capped rate, and travel cost. **Centralized planning (C)** coordinates assignments and route changes across the fleet using immediate production updates and delayed robot reports. **Decentralized planning (D)** uses one decision clock per robot. Each agent proposes its own claims and routes using local execution state, sensed traffic, and delayed production and peer messages.

The common execution layer authorizes physical movement, manages commitments and resource admission, and handles stopping and resumption. Economic projections use a deterministic forecast over the available information. [Centralized planner](docs/models/centralized-empc.md) · [Decentralized planner](docs/models/decentralized-empc.md) · [Cost model](docs/models/production-economics.md)

## Experiments and results

The study completed **336 eight-hour realizations**, forming **168 matched C/D pairs**. Each treatment cell used 12 shared replication seeds. One experiment varied demand from 0.5× to 2× and compared nominal pedestrian traffic with no trips. The other compared ordinary-only demand with a 10% rush probability and halved deadline allowance for rush orders at nominal workstation loads of 0.30, 0.60, and 0.85. Expenditure includes holding and lateness accrued by unfinished orders through the simulation horizon.

The experiments leave the benefit of economic valuation relative to a conventional distance- or time-minimizing planner unmeasured. [Experimental design and measurement definitions](docs/experiments.md)

<img src="docs/assets/paired-economic-results.png" width="730" alt="Four plots of paired expenditure differences and interactions with replication standard errors, across arrival multipliers and offered station loads.">

- **Paired expenditure and concentration.** Centralized planning incurred lower expenditure in **127 of 168** matched comparisons. The ten largest absolute differences accounted for **60.2%** of aggregate absolute differences. The pooled comparisons reuse scenario identities across conditions.
- **Expenditure varied by condition.** With nominal pedestrians, mean D minus C expenditure was **+1.94 million** synthetic cost units at 1.5× demand and **−3.34 million** at 2×. Replication SEs were 2.07 million and 4.20 million, respectively. Positive D minus C favors C on expenditure.
- **Motion and obstruction.** Greater realized travel accompanied lower expenditure in **79 of 168** comparisons. In that exploratory subset, the median differences were **5.48 km** more travel and **1.53 million synthetic cost units** less expenditure. Persistent physical obstruction can dominate economic performance. Neither architecture guarantees productive liveness.
- **Deadline pressure rarely changed terminal throughput.** Production completion counts were unchanged in **69 of 72** matched rush/reference comparisons. At 0.85 offered load, the mean urgency interaction was +358,231 synthetic cost units with an SE of 555,526.

## Compute and reproduction

| Workflow | Input and cost |
| --- | --- |
| `make demo` or `make demo-container` | One illustrative 420-second simulation and a 14.1-second animation. Measured command time was 102.43 s natively on macOS ARM64 with GIF and 59.98 s in Linux ARM64 Docker with MP4. Docker reported a 2.48 GB runtime image. |
| `make smoke BUNDLE=path/to/extracted-bundle` | Two 300-second scientific runs, using the bundle's smoke manifest and catalogue. The runtime writes resumable outputs to `outputs/science-smoke` by default. |
| `make figures BUNDLE=path/to/extracted-bundle` | Archived numerical inputs and the bundle's Python 3.12 plotting environment. The recorded clean regeneration took 42.19 s and produced 27 PDFs plus 27 PNGs. |
| Full experimental reproduction | 336 eight-hour workdays, totaling **2,688 simulated operating hours**. The original campaign used three 112-task Grid Engine arrays on Boston University's Shared Computing Cluster, with one slot per task and a concurrency limit of 12 per array. |

The original 336 completed runs sum to **2.97 hours of per-run execution wall time**. The median was **25.06 s** per run, the 95th percentile **77.74 s**, and the range **4.65–151.83 s**. Retrieved production run files total **730 MB**, including **724 MB** of telemetry and summaries. Parallel tasks contribute separately to the summed time. Production CPU-hours, queue delays and elapsed campaign wall time are unavailable from the retained records. [Measurement sources and reproduction commands](docs/reproduction.md)

The published runtime supports new experiments. Exact manuscript figure reproduction uses the separate checksum-pinned bundle. Full manuscript reruns use the scientific source frozen at `154f4f2fe35b9b9178f0a8e6f08e43f36ed57ff4`, the locked environment, and the original catalogue and manifests. The bundle was prepared separately from the Git checkout, and a public download location has yet to be verified.

## Engineering

The lockfile pins the Python environment. CI runs formatting, lint, type checks, and pytest, plus a 60-second runtime smoke test on each target architecture. GHCR publication uses the verified images after these jobs pass. [Technical documentation](docs/README.md) · [CI workflow](.github/workflows/verify.yml) · [Makefile](Makefile)

Experiments use JSON run specifications and named random streams derived from a root seed and replication ID. Matched architectures share scenario seeds. The batch runner records configuration, run identity, and completion state, and can retry interrupted attempts. The recorder streams versioned Parquet tables for production, communication, execution, workforce, and trajectories. Analysis and replay read those artifacts independently of the running simulator.

Use `make experiment` with an explicit manifest, catalogue, and output directory. `make status` reads recorded progress, and `make analyze` runs the existing offline batch analyzer. The original full campaign requires explicit acknowledgment in the container interface. [Experiment and analysis interface](docs/reproduction.md)

## Repository map

```text
src/autonomy_at_scale/  Simulation, planners, execution, persistence, and replay
analysis/              Offline experiment analysis
scripts/scc/          Campaign manifest and cluster job tooling
tests/                Automated tests and fixtures
benchmarks/           Performance workloads
docs/models/          Model specifications and implementation boundaries
outputs/              Local generated artifacts, excluded from Git
```

## Research and citation

Cole H. Shaigec, Boston University (2026). *When Less Motion Costs More: Economic Coordination of Industrial Robot Fleets*. Research manuscript and accompanying software. [Citation metadata](CITATION.cff)

No software license is currently specified. Contact the author about reuse or redistribution.
