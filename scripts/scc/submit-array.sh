#!/bin/bash
set -euo pipefail
umask 077

if (( $# != 6 )); then
    echo "usage: $0 DEPLOYMENT INPUT OUTPUT MAX_CONCURRENT WALLTIME INPUTS_SHA256" >&2
    exit 2
fi
deployment=$(cd "$1" && pwd -P)
input=$(cd "$2" && pwd -P)
output=$(mkdir -p "$3" && cd "$3" && pwd -P)
cap=$4 wall=$5 pins=$6
[[ $cap =~ ^[1-9][0-9]*$ && $wall =~ ^[0-9]+:[0-5][0-9]:[0-5][0-9]$ ]]
[[ $pins =~ ^[a-f0-9]{64}$ ]]
[[ $(sha256sum "$input/inputs.sha256" | cut -d' ' -f1) == "$pins" ]]
(cd "$deployment" && sha256sum -c image.sha256)
image_sha=$(cut -d' ' -f1 "$deployment/image.sha256")
[[ $image_sha =~ ^[a-f0-9]{64}$ ]]
(cd "$input" && sha256sum -c inputs.sha256)
count=$(python3 -c 'import json,sys; rows=json.load(open(sys.argv[1])); assert isinstance(rows,list) and rows; print(len(rows))' "$input/manifest.json")
(( cap <= count ))
mkdir -p "$output/logs"
exec qsub -terse -P "${PROJECT:?set PROJECT to the SCC project}" -N me570 \
    -l "h_rt=$wall" -t "1-$count" -tc "$cap" -o "$output/logs" \
    "$input/run-array.sh" "$input" "$output" "$deployment/image.sif" "$pins" "$image_sha"
