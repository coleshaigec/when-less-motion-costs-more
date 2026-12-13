#!/bin/bash
#$ -S /bin/bash
#$ -j y
#$ -r n

set -euo pipefail
umask 077
[[ ${NSLOTS:?Grid Engine must set NSLOTS} == 1 ]]
[[ ${SGE_TASK_ID:?Grid Engine must set SGE_TASK_ID} =~ ^[1-9][0-9]*$ ]]
input=$1 output=$2 image=$3 pins=$4 image_sha=$5
printf 'job=%s task=%s host=%s slots=%s image_sha256=%s\n' \
    "${JOB_ID:?Grid Engine must set JOB_ID}" "$SGE_TASK_ID" "$(hostname)" "$NSLOTS" "$image_sha"

export SINGULARITYENV_OPENBLAS_NUM_THREADS=1 SINGULARITYENV_OMP_NUM_THREADS=1
export SINGULARITYENV_MKL_NUM_THREADS=1 SINGULARITYENV_NUMEXPR_NUM_THREADS=1
export SINGULARITYENV_BLIS_NUM_THREADS=1 SINGULARITYENV_PYTHONDONTWRITEBYTECODE=1
singularity exec --cleanenv --contain --pwd /workspace \
    -B "$input:/input:ro,$output:/output:rw" "$image" \
    /opt/venv/bin/python /input/array-task.py run /input /output "$SGE_TASK_ID" "$pins" "$image_sha"

