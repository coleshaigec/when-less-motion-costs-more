FROM ghcr.io/astral-sh/uv:0.12.10@sha256:2bb3ebca0a796a155094a27773d290c4b074572e6107f171d88d086682fd2500 AS uv
FROM python:3.12.16-bookworm@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7 AS python-base

FROM python-base AS runtime-deps
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy
WORKDIR /workspace
COPY .python-version pyproject.toml uv.lock README.md ./
COPY src/autonomy_at_scale/ src/autonomy_at_scale/
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable

FROM python-base AS runtime
LABEL org.opencontainers.image.title="When Less Motion Costs More: Economic Coordination of Industrial Robot Fleets" \
      org.opencontainers.image.description="Scientific runtime for industrial robot fleet simulation and replay" \
      org.opencontainers.image.source="https://github.com/coleshaigec/when-less-motion-costs-more" \
      org.opencontainers.image.authors="Cole H. Shaigec"

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 1000 -g 1000 /workspace/outputs
COPY --from=runtime-deps /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" \
    HOME=/tmp \
    MPLBACKEND=Agg \
    MPLCONFIGDIR=/tmp/matplotlib \
    PYTHONDONTWRITEBYTECODE=1
WORKDIR /workspace
COPY scripts/demo.py scripts/demo.py
USER 1000:1000
CMD ["python", "-m", "autonomy_at_scale.experiment", "--help"]

FROM python-base AS development
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    PATH="/opt/venv/bin:$PATH" \
    P0_CONTAINER=1

WORKDIR /workspace
COPY .python-version pyproject.toml uv.lock README.md ./
COPY src/autonomy_at_scale/ src/autonomy_at_scale/
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked

COPY Makefile ./
COPY analysis/*.py analysis/
COPY tests/ tests/
RUN mkdir outputs

CMD ["bash"]
