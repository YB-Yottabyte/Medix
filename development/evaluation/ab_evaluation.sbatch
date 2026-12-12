#!/bin/bash
#SBATCH --job-name=medix-ab
#SBATCH --partition=public
#SBATCH --qos=class
#SBATCH --time=05:00:00
#SBATCH --cpus-per-task=4
#SBATCH --mem=24G
#SBATCH --output=medix-ab-%j.out
#SBATCH --error=medix-ab-%j.err

# Manual submission only. Paired A/B of two backend settings, one backend per arm.
# MEDIX_AB_EXPERIMENT=clip (default): clip extraction inline vs overlapped with the LLM.
# MEDIX_AB_EXPERIMENT=selector: today's fixed rule vs learned selector v2 + confidence gate; uses only
#   validation by default (MEDIX_AB_SPLITS=val) so the test split stays untouched until the final run.
#   Needs the fine-tuned reranker in data/models/medvidqa-reranker-minilm-v1.
# Two backends (one per arm) run on this node but never serve requests at the same time.
# MODE=pilot sends 5 val + 5 test questions per arm; MODE=full sends all 145 val + 155 test.
# Memory is raised to 24G because two backend processes each load MiniLM and CLIP.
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
fail() { echo "SETUP ERROR: $*" >&2; exit 1; }
EXPERIMENT="${MEDIX_AB_EXPERIMENT:-clip}"
if [[ "$EXPERIMENT" == selector ]]; then
  test -f data/models/medvidqa-reranker-minilm-v1/config.json || fail "fine-tuned reranker missing: cp -r data/performance/finetune-v1/models/ms-marco-MiniLM-L-6-v2 data/models/medvidqa-reranker-minilm-v1"
  test -f backend/selection/source_selector_v2.json || fail "backend/selection/source_selector_v2.json missing: copy the current backend code"
  SPLITS="${MEDIX_AB_SPLITS:-val}"
else
  SPLITS="${MEDIX_AB_SPLITS:-val,test}"
fi
test -f "$ENV_FILE" || fail "key file not found: $ENV_FILE"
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
case "$MODE" in
  pilot) LIMIT=(--limit 5) ;;
  full) LIMIT=() ;;
  *) echo "Invalid mode"; exit 2 ;;
esac
RUN_DIR="${MEDIX_EVAL_OUTPUT:-$PWD/data/performance/ab-$EXPERIMENT-$MODE-v1}"
RESUME=()
if [[ "${MEDIX_EVAL_RESUME:-0}" == 1 ]]; then RESUME=(--resume); fi
echo "Live evidence collection: $(python -c "import json,sys;print(json.load(open(sys.argv[1]))['video_count'])" "$COLLECTION") videos"
uv run --env-file "$ENV_FILE" --no-sync python -m development.evaluation.run_ab \
  --output "$RUN_DIR" --experiment "$EXPERIMENT" --splits "$SPLITS" "${LIMIT[@]}" "${RESUME[@]}"
