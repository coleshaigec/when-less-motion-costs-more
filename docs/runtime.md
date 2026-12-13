# Scientific runtime

The Dockerfile's `runtime` target installs the project and its runtime dependencies into
`/opt/venv` with `uv sync --locked --no-dev --no-editable`. It copies that environment into
the same digest-pinned Python 3.12 base and installs Debian's FFmpeg for H.264 encoding.
Matplotlib uses Agg for headless rendering. The default image user is numeric UID/GID
`1000:1000`.

```sh
make image
make demo-container
```

The default local image reference is `ghcr.io/coleshaigec/when-less-motion-costs-more:local`.
Both targets accept `IMAGE` as an override. The build uses the Docker daemon's native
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

The default container run matched the saved native P1 run on all 1,923 compared discrete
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
different environments and contemporaneous host loads. The pinned Python and uv image
indexes were inspected and both contain Linux AMD64 and ARM64 variants. Native AMD64
execution of this runtime remains to be verified in CI.
