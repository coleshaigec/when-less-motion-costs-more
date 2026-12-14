#!/bin/sh
set -eu

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

file() {
    [ -f "$1" ] && [ -r "$1" ] || fail "Set $2 to a readable file (received '$1')."
    printf '%s/%s\n' "$(cd -- "$(dirname -- "$1")" && pwd -P)" "$(basename -- "$1")"
}

directory() {
    [ -d "$1" ] || fail "Set $2 to an existing directory (received '$1')."
    (cd -- "$1" && pwd -P)
}

container() {
    uid=$(id -u)
    [ "$uid" -ne 0 ] || fail "Run the scientific targets as a non-root host user."
    docker run --rm --pull=never --network=none --user "$uid:$(id -g)" \
        -e OPENBLAS_NUM_THREADS=1 -e OMP_NUM_THREADS=1 -e MKL_NUM_THREADS=1 \
        --mount "type=bind,source=$PWD/scripts,target=/tools,readonly" "$@"
}

case "$1" in
    smoke|experiment)
        if [ "$1" = smoke ] && [ -n "${BUNDLE:-}" ]; then
            MANIFEST=${MANIFEST:-"$BUNDLE/reproduce/inputs/smoke.json"}
            CATALOGUE=${CATALOGUE:-"$BUNDLE/reproduce/inputs/route-catalogue.npz"}
        fi
        manifest=$(file "${MANIFEST:-}" MANIFEST)
        catalogue=$(file "${CATALOGUE:-}" CATALOGUE)
        [ -n "$OUTPUT" ] || fail "Set OUTPUT to the experiment results directory."
        mkdir -p -- "$OUTPUT"
        output=$(directory "$OUTPUT" OUTPUT)
        printf 'Image: %s\nManifest: %s\nCatalogue: %s\nOutput: %s\n' \
            "$IMAGE" "$manifest" "$catalogue" "$output"
        container --mount "type=bind,source=$manifest,target=/inputs/manifest.json,readonly" \
            --mount "type=bind,source=$catalogue,target=/inputs/catalogue.npz,readonly" \
            --mount "type=bind,source=$output,target=/results" \
            -e WORKERS -e RETRY -e ACK_FULL_CAMPAIGN "$IMAGE" python /tools/science.py "$1"
        ;;
    status)
        output=$(directory "$OUTPUT" OUTPUT)
        container --mount "type=bind,source=$output,target=/results,readonly" \
            "$IMAGE" python /tools/science.py status
        ;;
    analyze)
        output=$(directory "$OUTPUT" OUTPUT)
        batch=$(file "${BATCH:-}" BATCH)
        [ -n "$ANALYSIS_OUTPUT" ] || fail "Set ANALYSIS_OUTPUT to a new directory."
        [ ! -e "$ANALYSIS_OUTPUT" ] || fail "ANALYSIS_OUTPUT already exists. Choose a new directory."
        mkdir -p -- "$(dirname -- "$ANALYSIS_OUTPUT")"
        mkdir -- "$ANALYSIS_OUTPUT"
        analysis_output=$(directory "$ANALYSIS_OUTPUT" ANALYSIS_OUTPUT)
        container --mount "type=bind,source=$output,target=/results,readonly" \
            --mount "type=bind,source=$batch,target=/inputs/batch.json,readonly" \
            --mount "type=bind,source=$PWD/analysis/experiment1.py,target=/analysis.py,readonly" \
            --mount "type=bind,source=$analysis_output,target=/analysis-output" \
            "$IMAGE" python /analysis.py /inputs/batch.json /analysis-output
        ;;
    figures)
        bundle=$(directory "$BUNDLE" BUNDLE)
        cd "$bundle"
        [ -f figure_manifest.json ] && [ -f main_results.py ] && [ -f requirements.txt ] ||
            fail "BUNDLE must be the extracted manuscript reproduction bundle."
        "$FIGURE_PYTHON" - <<'PY'
import sys
from importlib.metadata import version
from pathlib import Path

if sys.version_info[:2] != (3, 12):
    sys.exit("Use the bundle's Python 3.12 environment.")
for line in Path("requirements.txt").read_text().splitlines():
    if line.strip() and not line.lstrip().startswith("#"):
        package, expected = line.strip().split("==")
        if version(package) != expected:
            sys.exit(f"Install the bundle's figure requirements, including {line}.")
PY
        MPLBACKEND=Agg "$FIGURE_PYTHON" main_results.py
        ;;
    *)
        fail "Unknown scientific target '$1'."
        ;;
esac
