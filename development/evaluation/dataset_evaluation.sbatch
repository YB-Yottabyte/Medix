#!/bin/bash
#SBATCH --job-name=medix-evaluation
#SBATCH --partition=public
#SBATCH --qos=class
#SBATCH --time=02:00:00
#SBATCH --cpus-per-task=4
#SBATCH --mem=16G
#SBATCH --output=medix-evaluation-%j.out
#SBATCH --error=medix-evaluation-%j.err

# Manual submission only. MODE is pilot (20) or full (3010).
# Resource settings follow the project's existing medix_live_backend.sbatch.
set -euo pipefail
module purge
module load mamba/latest
source activate medix
cd "${MEDIX_PROJECT_ROOT:-$HOME/Medix}"
WORK_ROOT="/scratch/$USER/medix-work"
export HF_HOME="$WORK_ROOT/huggingface"
export UV_CACHE_DIR="$WORK_ROOT/uv-cache"
export UV_OFFLINE=1
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4
export MEDIX_VIDEO_CACHE="${MEDIX_VIDEO_CACHE:-$WORK_ROOT/validation-check-65027646/videos}"
export MEDIX_TRANSCRIPT_CACHE="${MEDIX_TRANSCRIPT_CACHE:-$PWD/development/evaluation/results/week1/2026-10-04-final-resource-snapshot-v1/transcript_cache}"
export MEDIX_VIDEO_CATALOG="$PWD/data/medvidqa_video_catalog.json"
export MEDIX_FEATURE_CACHE="$WORK_ROOT/live-features"
export MEDIX_MAX_EVIDENCE_CANDIDATES=2
export MEDIX_VISION_PROVIDER=voyager ASU_RC_MODEL=qwen35-27b
export MEDIX_CONFIG="${MEDIX_CONFIG:-$PWD/backend/config.example.yaml}"
ENV_FILE="${MEDIX_VOYAGER_ENV_FILE:-$PWD/backend/.env.sol.local}"
test -f "$ENV_FILE"
test -f "$MEDIX_CONFIG"
test -d "$MEDIX_VIDEO_CACHE"
test -d "$MEDIX_TRANSCRIPT_CACHE"
command -v ffmpeg >/dev/null
command -v curl >/dev/null
COLLECTION="$WORK_ROOT/single-question-collection-$SLURM_JOB_ID.json"
uv run --no-sync python -m development.scripts.build_runtime_collection \
  --catalog "$MEDIX_VIDEO_CATALOG" --transcript-cache "$MEDIX_TRANSCRIPT_CACHE" \
  --video-cache "$MEDIX_VIDEO_CACHE" --output "$COLLECTION"
export MEDIX_SUPPORTED_VIDEO_COLLECTION="$COLLECTION"
unset ASU_RC_API_KEY
MODE="${MEDIX_EVAL_MODE:-pilot}"
case "$MODE" in pilot|full) ;; *) echo "Invalid mode"; exit 2;; esac
RUN_DIR="${MEDIX_EVAL_OUTPUT:-$PWD/data/performance/sol-$MODE-v1}"
RESUME=()
if [[ "${MEDIX_EVAL_RESUME:-0}" == 1 ]]; then RESUME=(--resume); fi
uv run --env-file "$ENV_FILE" --no-sync python -m development.evaluation.run_dataset \
  --mode "$MODE" --output "$RUN_DIR" "${RESUME[@]}"
