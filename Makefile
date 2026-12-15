.DEFAULT_GOAL := help

export DEV_UID := $(shell id -u)
export DEV_GID := $(shell id -g)
RUNTIME_REPOSITORY := ghcr.io/coleshaigec/when-less-motion-costs-more

image: export IMAGE ?= $(RUNTIME_REPOSITORY):local
pull demo-container smoke experiment status analyze: export IMAGE ?= $(RUNTIME_REPOSITORY):latest

demo demo-container: export DEMO_ARCH ?= centralized
demo demo-container: export DEMO_SEED ?= 16956369216783012111
demo demo-container: export DEMO_HORIZON ?= 420
demo demo-container: export DEMO_OUTPUT ?= outputs/demo
demo demo-container: export DEMO_FORMAT ?= auto

smoke experiment status analyze figures: export BUNDLE ?=
smoke experiment: export MANIFEST ?=
smoke experiment: export CATALOGUE ?=
smoke experiment: export WORKERS ?= 1
smoke experiment: export RETRY ?= 0
experiment: export ACK_FULL_CAMPAIGN ?= 0
smoke: export OUTPUT ?= outputs/science-smoke
experiment status analyze: export OUTPUT ?=
analyze: export BATCH ?=
analyze: export ANALYSIS_OUTPUT ?=
figures: export FIGURE_PYTHON ?= .venv/bin/python

.PHONY: help demo image pull demo-container smoke experiment status analyze figures build shell format lint typecheck test verify

help:
	@printf '%s\n' \
		'make help       List available targets' \
		'make demo       Run a short fleet simulation and render an animation' \
		'make image      Build the runtime as :local (IMAGE overrides)' \
		'make pull       Pull the published runtime :latest (IMAGE overrides)' \
		'make demo-container  Run the demo with :latest (IMAGE overrides)' \
		'                Demo overrides: DEMO_ARCH, DEMO_SEED, DEMO_HORIZON, DEMO_OUTPUT, DEMO_FORMAT' \
		'make smoke      Run the two-run smoke (BUNDLE or MANIFEST and CATALOGUE)' \
		'make experiment Run MANIFEST with CATALOGUE into OUTPUT (WORKERS defaults to 1)' \
		'                RETRY=1 resumes noncomplete attempts, ACK_FULL_CAMPAIGN=1 permits the full campaign' \
		'make status     Read recorded run states under OUTPUT' \
		'make analyze    Analyze BATCH from OUTPUT into a fresh ANALYSIS_OUTPUT' \
		'make figures    Regenerate figures from BUNDLE with its FIGURE_PYTHON' \
		'make build      Build the development image' \
		'make shell      Open a Bash shell in the development container' \
		'make format     Apply Ruff formatting to source and tests' \
		'make lint       Check source and tests with Ruff' \
		'make typecheck  Run Pyright' \
		'make test       Run pytest' \
		'make verify     Check formatting, lint, types, and tests'

demo:
	uv run --locked --no-dev python scripts/demo.py

image:
	docker build --target runtime --tag "$$IMAGE" .

pull:
	docker pull "$$IMAGE"

demo-container:
	@set -eu; \
	uid=$$(id -u); \
	gid=$$(id -g); \
	if [ "$$uid" -eq 0 ]; then \
		printf '%s\n' 'Run make demo-container as a non-root host user.' >&2; \
		exit 1; \
	fi; \
	mkdir -p -- "$$DEMO_OUTPUT"; \
	output=$$(cd -- "$$DEMO_OUTPUT" && pwd -P); \
	printf 'Host output directory: %s\n' "$$output"; \
	docker run --rm --pull=never --network=none --user "$$uid:$$gid" \
		--mount "type=bind,source=$$output,target=/workspace/outputs" \
		-e DEMO_ARCH -e DEMO_SEED -e DEMO_HORIZON -e DEMO_FORMAT \
		-e DEMO_OUTPUT=/workspace/outputs "$$IMAGE" python scripts/demo.py

smoke experiment status analyze figures:
	sh scripts/science.sh $@

build:
	docker compose build dev

shell:
	docker compose run --rm dev bash

ifeq ($(P0_CONTAINER),1)
format:
	ruff format .

lint:
	ruff check .

typecheck:
	pyright --pythonpath "$(UV_PROJECT_ENVIRONMENT)/bin/python"

test:
	python -m pytest

verify:
	ruff format --check .
	$(MAKE) lint
	$(MAKE) typecheck
	$(MAKE) test
else
format lint typecheck test verify:
	docker compose run --rm -T dev make $@
endif
