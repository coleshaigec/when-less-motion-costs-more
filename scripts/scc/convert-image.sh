#!/bin/bash
# Run on an SCC host where Docker archive conversion is permitted.
set -euo pipefail
umask 077
cd "$1"
sha256sum -c archive.sha256
test ! -e image.sif
test ! -e image.sha256
scratch=$(mktemp -d "${2:?pass the SCC local scratch directory}/me570.XXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
export SINGULARITY_TMPDIR="$scratch" SINGULARITY_CACHEDIR="$scratch/cache"
singularity --version
singularity build --disable-cache "$scratch/image.sif" docker-archive://image.tar
cp "$scratch/image.sif" image.sif
sha256sum image.sif > image.sha256
sha256sum -c image.sha256
chmod a-w image.sif image.sha256
