# When Less Motion Costs More: Economic Coordination of Industrial Robot Fleets

[![Verify](https://github.com/coleshaigec/when-less-motion-costs-more/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/coleshaigec/when-less-motion-costs-more/actions/workflows/verify.yml)

When mobile robots share aisles and docks with people and other robots, a short route can still leave a workstation waiting for material. This research platform studies how centralized and decentralized fleet coordination affect production expenditure under changing demand, pedestrian traffic, and deadline pressure.

The platform couples online economic planning with discrete-event simulation. Both architectures share one production and execution model, with trajectories, resource conflicts, and order histories recorded for offline analysis.

<img src="docs/assets/facility-schematic.png" width="600" alt="Simulated facility showing receiving, dispatch, four production areas, robot routes, pedestrian crossings, parking buffers, and a narrow passage.">

## Quick start

From the repository root, run with GNU Make, Python 3.12, and `uv` on Linux or macOS.

```sh
make demo
```

The target uses the locked Python environment, builds a route catalogue, runs 420 simulated seconds with centralized planning and a fixed seed, then renders a roughly 14-second animation headlessly. It writes a new `outputs/demo/run-*` directory on every invocation and prints the exact animation path. Open `fleet.mp4` or `fleet.gif` in a media player or browser. The run directory also contains `telemetry/central-summary.json` and the recorded JSON and Parquet files.

```sh
make demo DEMO_ARCH=decentralized DEMO_SEED=42 DEMO_HORIZON=90 DEMO_OUTPUT=outputs/demo-d
```

`DEMO_HORIZON` accepts up to 600 simulated seconds and `DEMO_OUTPUT` sets the parent directory for new runs. `DEMO_FORMAT=auto` uses MP4 when FFmpeg is on `PATH` and GIF otherwise. Set `DEMO_FORMAT=gif` to use the locked Python dependencies alone, or `DEMO_FORMAT=mp4` to require FFmpeg with H.264 encoding.

### Docker quick start

With Docker and GNU Make, pull the published runtime and run the demo. The image targets Linux AMD64 and ARM64, including Linux containers on Docker Desktop. The container supplies Python 3.12 and FFmpeg.

```sh
git clone https://github.com/coleshaigec/when-less-motion-costs-more
cd when-less-motion-costs-more
make pull
make demo-container
```

The published image is `ghcr.io/coleshaigec/when-less-motion-costs-more:latest`. Anonymous pulls are available once the package is public. The default container demo writes `fleet.mp4`, the summary, and telemetry under the host's `DEMO_OUTPUT`. All `DEMO_*` overrides apply.

`make image` builds the `:local` tag. To run it, use `make demo-container IMAGE=ghcr.io/coleshaigec/when-less-motion-costs-more:local`. For reproducible execution, pass an `IMAGE` reference with an immutable `@sha256:…` digest to both `make pull` and `make demo-container`. Tags such as `:latest` can move. [Runtime and release details](docs/runtime.md)

## Simulation environment

- **Ongoing production and transport.** Orders arrive throughout a simulated shift. The production model supports routes with workstation operations and transport legs. The study uses six recurring flow templates with one transport leg and one operation per incoming order, Erlang service times, and arrivals from a two-state Markov-modulated Poisson process.
- **Shared industrial space.** The study uses five robots on a directed graph in a synthetic 60 m × 100 m facility with receiving, dispatch, four production areas, parking buffers, a perimeter bypass, crossings, and a narrow passage. Dock access, handling and resource occupancy can delay or stop transport.
- **Pedestrian disturbances.** A finite workforce follows a shift and break schedule on a separate walking graph. Robots yield at shared space, and the simulator records stops, blocked time, contact episodes, and sustained wait-for cycles.

The model assumes piecewise-linear motion, local sensing, and instantaneous braking. Its outputs describe behavior under these simulated assumptions. [Facility execution model](docs/models/robot-execution.md) · [Pedestrian model](docs/models/pedestrian-dynamics.md)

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

The experiments leave the benefit of economic valuation relative to a conventional distance- or time-minimizing planner unmeasured.

<img src="docs/assets/paired-economic-results.png" width="730" alt="Four plots of paired expenditure differences and interactions with replication standard errors, across arrival multipliers and offered station loads.">

- **Paired expenditure and concentration.** Centralized planning incurred lower expenditure in **127 of 168** matched comparisons. The ten largest absolute differences accounted for **60.2%** of aggregate absolute differences. The pooled comparisons reuse scenario identities across conditions.
- **Expenditure varied by condition.** With nominal pedestrians, mean D minus C expenditure was **+1.94 million** synthetic cost units at 1.5× demand and **−3.34 million** at 2×. Replication SEs were 2.07 million and 4.20 million, respectively. Positive D minus C favors C on expenditure.
- **Motion and obstruction.** Greater realized travel accompanied lower expenditure in **79 of 168** comparisons. In that exploratory subset, the median differences were **5.48 km** more travel and **1.53 million synthetic cost units** less expenditure. Persistent physical obstruction can dominate economic performance. Neither architecture guarantees productive liveness.
- **Deadline pressure rarely changed terminal throughput.** Production completion counts were unchanged in **69 of 72** matched rush/reference comparisons. At 0.85 offered load, the mean urgency interaction was +358,231 synthetic cost units with an SE of 555,526.

## Engineering and reproduction

The lockfile pins the Python environment. CI runs formatting, lint, type checks, and pytest, plus a 60-second runtime smoke test on each target architecture. GHCR publication uses the verified images after these jobs pass. [CI workflow](.github/workflows/verify.yml) · [Makefile](Makefile)

Experiments use JSON run specifications and named random streams derived from a root seed and replication ID. Matched architectures share scenario seeds. The batch runner records configuration, run identity, and completion state, and can retry interrupted attempts. The recorder streams versioned Parquet tables for production, communication, execution, workforce, and trajectories. Analysis and replay read those artifacts independently of the running simulator.

**Paper figures.** From the root of the separately supplied paper artifact bundle, use a Python 3.12 environment with the bundle's `requirements.txt` installed and run `python main_results.py`. This regenerates figures from checksum-pinned numerical inputs without rerunning simulation. The bundle and original telemetry are separate from the Git checkout.

**Full campaign.** The same bundle includes the scientific source at the campaign revision, its lockfile, the original manifests, and the route catalogue. From the extracted bundle root, run the following to execute the 336-run campaign locally. Allow substantially more time and storage than for the demonstration. The original campaign ran in job arrays on Boston University's Shared Computing Cluster.

```sh
cd reproduce
uv sync --locked --no-dev
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 uv run --locked --no-dev \
    python -m autonomy_at_scale.experiment inputs/campaign.json \
    inputs/route-catalogue.npz results --workers 1 --retry
```

The bundle also includes `inputs/smoke.json` for a two-run check with the pinned inputs. A different numerical backend or operating system can change run identities or numerical results.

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

Cole H. Shaigec, Boston University. *When Less Motion Costs More: Economic Coordination of Industrial Robot Fleets*. Research manuscript and accompanying software. [Repository](https://github.com/coleshaigec/when-less-motion-costs-more)
