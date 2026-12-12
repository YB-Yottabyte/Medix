#!/bin/bash
#SBATCH --job-name=medix-recall
#SBATCH --partition=public
#SBATCH --qos=class
#SBATCH --time=10:00:00
#SBATCH --cpus-per-task=4
#SBATCH --mem=32G
#SBATCH --gres=gpu:1
#SBATCH --output=medix-recall-%j.out
#SBATCH --error=medix-recall-%j.err

# Manual submission only. Does rewriting the question (Qwen, 3 rewrites) help search find the right video?
# Step 1 asks Qwen for rewrites (Ollama on this GPU); step 2 searches with the original + rewrites.
# MEDIX_SELECTION_SPLITS=val (default, ~20 min) | train (~3-5 h) | val,train
# MEDIX_RECALL_LIMIT=20 runs only the first 20 questions (smoke test).
# Ollama settings: see development/evaluation/start_ollama.sh (use MEDIX_OLLAMA_MODELS=$HOME/.ollama-sol/models).
# Re-submitting continues where it stopped.
set -euo pipefail
module purge
module load mamba/latest
source activate medix
cd "${MEDIX_PROJECT_ROOT:-$HOME/Medix}"
fail() { echo "SETUP ERROR: $*" >&2; exit 1; }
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
MODEL="${MEDIX_PICKER_MODEL:-qwen3.6:27b}"
test -f "$MEDIX_CONFIG" || fail "config not found: $MEDIX_CONFIG"
test -d "$MEDIX_VIDEO_CACHE" || fail "video folder not found: $MEDIX_VIDEO_CACHE (set MEDIX_VIDEO_CACHE)"
test -d "$MEDIX_TRANSCRIPT_CACHE" || fail "transcript folder not found: $MEDIX_TRANSCRIPT_CACHE (set MEDIX_TRANSCRIPT_CACHE)"
test -f "$MEDIX_VIDEO_CATALOG" || fail "catalog not found: $MEDIX_VIDEO_CATALOG"
command -v uv >/dev/null || fail "uv not on PATH"
source development/evaluation/start_ollama.sh
echo "Setup OK: $MODEL at $URL, transcripts=$MEDIX_TRANSCRIPT_CACHE" >&2
COLLECTION="$WORK_ROOT/recall-collection-$SLURM_JOB_ID.json"
uv run --no-sync python -m development.scripts.build_runtime_collection \
  --catalog "$MEDIX_VIDEO_CATALOG" --transcript-cache "$MEDIX_TRANSCRIPT_CACHE" \
  --video-cache "$MEDIX_VIDEO_CACHE" --output "$COLLECTION"
export MEDIX_SUPPORTED_VIDEO_COLLECTION="$COLLECTION"
RUN_DIR="${MEDIX_EVAL_OUTPUT:-$PWD/data/performance/recall-v1}"
LIMIT=()
if [[ -n "${MEDIX_RECALL_LIMIT:-}" ]]; then LIMIT=(--limit "$MEDIX_RECALL_LIMIT"); fi
IFS=',' read -r -a SPLIT_LIST <<< "${MEDIX_SELECTION_SPLITS:-val}"
for split in "${SPLIT_LIST[@]}"; do
  case "$split" in train|val) ;; *) echo "Only train/val here; test is for the final report"; exit 2 ;; esac
  uv run --no-sync python -m development.evaluation.measure_recall rewrite --split "$split" \
    --url "$URL" --model "$MODEL" --out "$RUN_DIR/$split.rewrites.jsonl" "${LIMIT[@]}"
  uv run --no-sync python -m development.evaluation.measure_recall measure --split "$split" \
    --rewrites "$RUN_DIR/$split.rewrites.jsonl" --out "$RUN_DIR/$split.recall.jsonl" "${LIMIT[@]}"
done
