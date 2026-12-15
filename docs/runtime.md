# Scientific runtime

## Native development

On Linux or macOS with GNU Make, Python 3.12 and `uv`, run `make demo` from
the repository root. It creates a new run directory, builds the route
catalogue and simulates 420 seconds with centralized planning and a fixed
seed. Headless rendering uses MP4 when FFmpeg is on `PATH`, with GIF as
the fallback. The command prints the animation and telemetry paths.

```sh
make demo DEMO_ARCH=decentralized DEMO_SEED=42 DEMO_HORIZON=90 DEMO_OUTPUT=outputs/demo-d
```

The horizon is capped at 600 simulated seconds. Set `DEMO_FORMAT=gif` to
use the locked Python environment alone, or `DEMO_FORMAT=mp4` to require
FFmpeg with H.264 support. Use `make verify` to run formatting, lint,
type checking and pytest in the development container.

## Container runtime

The Dockerfile's `runtime` target installs the project and its runtime dependencies into
`/opt/venv` with `uv sync --locked --no-dev --no-editable`. It copies that environment into
the same digest-pinned Python 3.12 base and installs Debian's FFmpeg for H.264 encoding.
Matplotlib uses Agg for headless rendering. The default image user is numeric UID/GID
`1000:1000`.

```sh
make image
make demo-container IMAGE=ghcr.io/coleshaigec/when-less-motion-costs-more:local
```

The default build tag is `ghcr.io/coleshaigec/when-less-motion-costs-more:local`.
`make pull` and `make demo-container` default to the same repository's `:latest` tag.
All three targets accept `IMAGE` as an override. The build uses the Docker daemon's native
platform. It can fetch the pinned parent images, locked Python distributions, and FFmpeg
packages. The lockfile fixes Python versions and distributions. FFmpeg and its system
dependencies resolve from Debian repositories at image build time.

`make demo-container` invokes `python scripts/demo.py` with the same `DEMO_ARCH`,
`DEMO_SEED`, `DEMO_HORIZON`, and `DEMO_FORMAT` as the native target. It bind-mounts the
host `DEMO_OUTPUT` directory at `/workspace/outputs` and runs with the calling host user's
UID and GID. Run the target as a non-root user with Docker access. The target prints the
host directory before running. A reported container path such as
`/workspace/outputs/run-XXXX/fleet.mp4` corresponds to
`<DEMO_OUTPUT>/run-XXXX/fleet.mp4` on the host. The container uses the local image and runs
with networking disabled. Each invocation creates a fresh run directory.

### Direct CLI access

Supply a command after the image reference to use another entrypoint. For example:

```sh
docker run --rm --pull=never --network=none \
    ghcr.io/coleshaigec/when-less-motion-costs-more:local \
    python -m autonomy_at_scale.route_catalogue --help
```

For commands that write files, bind-mount a writable host output directory and pass
`--user "$(id -u):$(id -g)"` as in the Make target. Mount input files separately, with read-only
access where appropriate. The existing development and CI workflows use the Dockerfile's final
`development` target. Paper campaign and figure reproduction continues to use the pinned
artifact bundle.

### Runtime verification

The first local runtime build took 208.11 s including layer export and unpacking. Docker
reported 2,482,653,668 bytes for the Linux ARM64 image. The image ran Python 3.12.16 and
FFmpeg 5.1.9 on Docker Desktop 29.8.0. Direct invocation of the route catalogue CLI worked
under the image's default non-root identity.

| Verification | Observed result |
| --- | --- |
| Default centralized run, 420 simulated seconds | Three production and three transport completions. Eight readable Parquet files and completed-run metadata. The 83,073-byte H.264 MP4 fully decoded as 141 frames at 582 × 848 for 14.1 s. |
| `DEMO_ARCH=decentralized DEMO_SEED=2026 DEMO_HORIZON=57` | The resolved configuration matched all three overrides. The H.264 MP4 fully decoded as 30 frames. |
| `DEMO_ARCH=bogus` | Make exited with status 2. The mounted output directory contained no run. |
| Output ownership | After container removal, both runs' outputs belonged to the calling host UID/GID (501:20). The host user copied the media and opened the summary for writing without elevation. |

The default container run matched the recorded native demonstration on all 1,923 compared discrete
fields and every compared floating-point value. Checks included the scientific summary,
Parquet row counts, and selected production, execution, and trajectory fields. Numeric
tolerances were `1e-8` absolute and `1e-10` relative, allowing small cross-platform
roundoff near model coordinates and in accumulated costs. Maximum observed difference was
zero. Wall-clock timers, peak RSS and artifact byte counts were excluded from the
scientific comparison.

| Default run | Catalogue wall time | Simulation wall time | Render wall time | Total command wall time |
| --- | ---: | ---: | ---: | ---: |
| Native macOS ARM64, GIF | 3.41 s | 15.64 s | 82.91 s | 102.43 s |
| Docker Linux ARM64, MP4 | 9.92 s | 9.85 s | 33.78 s | 59.98 s |

Both runs rendered the same 420 simulated seconds. These single-run timings span
different environments and host loads. Both Linux AMD64 and Linux ARM64
runtime smoke tests also passed on native GitHub-hosted runners.

### Continuous delivery

The [Verify workflow](../.github/workflows/verify.yml) keeps the existing development
checks and runs a 60-second, fixed-seed smoke test on native AMD64 and ARM64 runners.
Each job exports one runtime archive, loads it for the smoke test, validates the
scientific outputs, and fully decodes the MP4. Eligible push jobs upload that same
archive and its image configuration digest.

Pull requests get the same verification jobs. Push triggers cover `main` and stable
version tags. The workflow cancels superseded runs for the same ref and uses separate
build caches for AMD64 and ARM64.

Publication requires the development checks and both runtime matrix jobs to pass on
a push to the canonical repository's main branch or a release tag. Only the publisher
has `packages: write`, and it uses GitHub's built-in `GITHUB_TOKEN`. The publisher
checks the archive hashes, loads the tested images, pushes candidate images, then
checks each registry manifest against the configuration digest from its tested archive. It
assembles the index from the two candidate manifest digests and verifies the platform
mapping. The run summary records the index digest and its source commit.

Each publication gets `sha-<full-commit>`. The current verified main tip also gets
`latest`. Stable Git tags of the form `vMAJOR.MINOR.PATCH` publish the matching image
tag. All tags are mutable, including source-traceability tags when a build is repeated.
The index digest is the immutable reference. [Docker image index documentation](https://docs.docker.com/reference/cli/docker/buildx/imagetools/create)

The [verified publication](https://github.com/coleshaigec/when-less-motion-costs-more/actions/runs/49340022419)
passed the quality gates, both native runtime jobs and publication. A clean
checkout pulled the image anonymously and ran the default 420-second demo.
The host received an 83,073-byte MP4 which decoded all 141 frames. The
published index includes Linux AMD64 and ARM64. The digest below also
pulled anonymously and ran the experiment CLI. The clean-checkout demo
completed in 31.51 s of command wall time on the test host. Its summary
reported three production and three transport completions at 420 simulated
seconds, and all eight Parquet tables were readable and writable by the
host user.

```sh
ref=ghcr.io/coleshaigec/when-less-motion-costs-more@sha256:5e1f61c93e97078edfa09d3bec6c578c22b7bdcd047db516b48b71ddb9918d3e
docker manifest inspect "$ref"
make pull IMAGE="$ref"
make demo-container IMAGE="$ref"
```
