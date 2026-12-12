#!/bin/bash
#SBATCH --job-name=medix-rerank
#SBATCH --partition=public
#SBATCH --qos=class
#SBATCH --time=10:00:00
#SBATCH --cpus-per-task=4
#SBATCH --mem=24G
#SBATCH --gres=gpu:1
#SBATCH --output=medix-rerank-%j.out
#SBATCH --error=medix-rerank-%j.err

# Manual submission only. Compares cross-encoder rerankers on the top 30 retrieved videos.
# Retrieval + transcript windows + rerankers only: no LLM, no API key.
# First cache the models once on the login node (needs internet):
#   HF_HOME=/scratch/$USER/medix-work/huggingface uv run --no-sync python -m development.evaluation.measure_rerank --download-only
# MEDIX_SELECTION_SPLITS=val (default, ~30 min) | train (~7-8 h) | val,train
# MEDIX_RERANK_MODELS=comma-separated model ids (default: MiniLM, MedCPT, bge-reranker-v2-m3, Qwen3-Reranker-0.6B)
# Uses a GPU: Qwen3-Reranker and bge-v2-m3 are too slow on CPU (~9 s per 10 passages).
# Re-submit with MEDIX_EVAL_RESUME=1 to continue an interrupted run.
set -euo pipefail
module purge
module load mamba/latest
source activate medix
cd "${MEDIX_PROJECT_ROOT:-$HOME/Medix}"
WORK_ROOT="/scratch/$USER/medix-work"
export HF_HOME="$WORK_ROOT/huggingface"
export HF_HUB_OFFLINE=1
export UV_CACHE_DIR="$WORK_ROOT/uv-cache"
export UV_OFFLINE=1
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4
export MEDIX_VIDEO_CACHE="${MEDIX_VIDEO_CACHE:-$WORK_ROOT/validation-check-65027646/videos}"
SNAPSHOT=results/week1/2026-10-04-final-resource-snapshot-v1/transcript_cache
DEFAULT_TRANSCRIPTS="$PWD/development/evaluation/$SNAPSHOT"
[[ -d "$DEFAULT_TRANSCRIPTS" ]] || DEFAULT_TRANSCRIPTS="$PWD/evaluation/$SNAPSHOT"  # older checkout layout
export MEDIX_TRANSCRIPT_CACHE="${MEDIX_TRANSCRIPT_CACHE:-$DEFAULT_TRANSCRIPTS}"
export MEDIX_VIDEO_CATALOG="$PWD/data/medvidqa_video_catalog.json"
export MEDIX_FEATURE_CACHE="$WORK_ROOT/live-features"
export MEDIX_CONFIG="${MEDIX_CONFIG:-$PWD/backend/config.example.yaml}"
fail() { echo "SETUP ERROR: $*" >&2; exit 1; }
test -f "$MEDIX_CONFIG" || fail "config not found: $MEDIX_CONFIG"
test -d "$MEDIX_VIDEO_CACHE" || fail "video folder not found: $MEDIX_VIDEO_CACHE (set MEDIX_VIDEO_CACHE)"
test -d "$MEDIX_TRANSCRIPT_CACHE" || fail "transcript folder not found: $MEDIX_TRANSCRIPT_CACHE (set MEDIX_TRANSCRIPT_CACHE)"
test -f "$MEDIX_VIDEO_CATALOG" || fail "catalog not found: $MEDIX_VIDEO_CATALOG"
command -v uv >/dev/null || fail "uv not on PATH"
echo "Setup OK: transcripts=$MEDIX_TRANSCRIPT_CACHE" >&2
COLLECTION="$WORK_ROOT/rerank-collection-$SLURM_JOB_ID.json"
uv run --no-sync python -m development.scripts.build_runtime_collection \
  --catalog "$MEDIX_VIDEO_CATALOG" --transcript-cache "$MEDIX_TRANSCRIPT_CACHE" \
  --video-cache "$MEDIX_VIDEO_CACHE" --output "$COLLECTION"
export MEDIX_SUPPORTED_VIDEO_COLLECTION="$COLLECTION"
RUN_DIR="${MEDIX_EVAL_OUTPUT:-$PWD/data/performance/rerank-v1}"
MODELS=()
if [[ -n "${MEDIX_RERANK_MODELS:-}" ]]; then MODELS=(--models "$MEDIX_RERANK_MODELS"); fi
RESUME=()
if [[ "${MEDIX_EVAL_RESUME:-0}" == 1 ]]; then RESUME=(--resume); fi
IFS=',' read -r -a SPLIT_LIST <<< "${MEDIX_SELECTION_SPLITS:-val}"
for split in "${SPLIT_LIST[@]}"; do
  case "$split" in train|val) ;; *) echo "Only train/val here; test is for the final report"; exit 2 ;; esac
  uv run --no-sync python -m development.evaluation.measure_rerank \
    --split "$split" --output "$RUN_DIR" "${MODELS[@]}" "${RESUME[@]}"
done
