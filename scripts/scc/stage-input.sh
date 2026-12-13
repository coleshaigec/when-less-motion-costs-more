#!/bin/bash
set -euo pipefail
umask 077
if (( $# != 3 )); then
    echo "usage: $0 MANIFEST CATALOGUE NEW_INPUT_DIR" >&2
    exit 2
fi
scripts=$(cd "$(dirname "$0")" && pwd -P)
mkdir "$3"
cp "$1" "$3/manifest.json"
cp "$2" "$3/catalogue.npz"
cp "$scripts"/{run-array.sh,array-task.py} "$3/"
cd "$3"
shasum -a 256 manifest.json catalogue.npz run-array.sh array-task.py > inputs.sha256
chmod a-w ./*
shasum -a 256 inputs.sha256
