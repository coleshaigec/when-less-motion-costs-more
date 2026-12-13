.DEFAULT_GOAL := help

export DEV_UID := $(shell id -u)
export DEV_GID := $(shell id -g)

demo: export DEMO_ARCH ?= centralized
demo: export DEMO_SEED ?= 16956369216783012111
demo: export DEMO_HORIZON ?= 420
demo: export DEMO_OUTPUT ?= outputs/demo
demo: export DEMO_FORMAT ?= auto

.PHONY: help demo build shell format lint typecheck test verify

help:
	@printf '%s\n' \
		'make help       List available targets' \
		'make demo       Run a short fleet simulation and render an animation' \
		'                Overrides: DEMO_ARCH, DEMO_SEED, DEMO_HORIZON, DEMO_OUTPUT, DEMO_FORMAT' \
		'make build      Build the development image' \
		'make shell      Open a Bash shell in the development container' \
		'make format     Apply Ruff formatting to source and tests' \
		'make lint       Check source and tests with Ruff' \
		'make typecheck  Run Pyright' \
		'make test       Run pytest' \
		'make verify     Check formatting, lint, types, and tests'

demo:
	uv run --locked --no-dev python scripts/demo.py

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
