#!/bin/bash
#SBATCH --job-name=medix-embed
#SBATCH --partition=public
#SBATCH --qos=class
#SBATCH --time=08:00:00
#SBATCH --cpus-per-task=4
#SBATCH --mem=32G
#SBATCH --gres=gpu:1
#SBATCH --output=medix-embed-%j.out
#SBATCH --error=medix-embed-%j.err

# Manual submission only. Compares text-embedding models (MiniLM baseline, Qwen3-Embedding-0.6B,
# EmbeddingGemma 2) by rebuilding the search index and moment finder with each. No LLM, CLIP or API key.
# Needs a GPU: building the index with a 0.6B model on 4 CPU cores takes hours.
# First cache the models once on the login node (needs internet):
#   HF_HOME=/scratch/$USER/medix-work/huggingface uv run --no-sync python -m development.evaluation.measure_embeddings --download-only
# MEDIX_SELECTION_SPLITS=val (default) | train | val,train
# MEDIX_EMBED_MODELS=comma-separated model ids; the first is the baseline
# EmbeddingGemma 2 needs newer packages than the server uses. They are layered on for this job only
# (Medix's own environment is unchanged). Warm the uv cache once on the login node (needs internet):
#   UV_CACHE_DIR=/scratch/$USER/medix-work/uv-cache uv run --no-sync --with transformers==5.24.0 \
#     --with sentence-transformers==6.3.0 --with torchvision --with pillow python -c "import transformers"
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
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader >&2 || echo "WARNING: no GPU visible; this will be slow" >&2
COLLECTION="$WORK_ROOT/embed-collection-$SLURM_JOB_ID.json"
uv run --no-sync python -m development.scripts.build_runtime_collection \
  --catalog "$MEDIX_VIDEO_CATALOG" --transcript-cache "$MEDIX_TRANSCRIPT_CACHE" \
  --video-cache "$MEDIX_VIDEO_CACHE" --output "$COLLECTION"
export MEDIX_SUPPORTED_VIDEO_COLLECTION="$COLLECTION"
RUN_DIR="${MEDIX_EVAL_OUTPUT:-$PWD/data/performance/embeddings-v1}"
MODELS=()
if [[ -n "${MEDIX_EMBED_MODELS:-}" ]]; then MODELS=(--models "$MEDIX_EMBED_MODELS"); fi
RESUME=()
if [[ "${MEDIX_EVAL_RESUME:-0}" == 1 ]]; then RESUME=(--resume); fi
IFS=',' read -r -a SPLIT_LIST <<< "${MEDIX_SELECTION_SPLITS:-val}"
for split in "${SPLIT_LIST[@]}"; do
  case "$split" in train|val) ;; *) echo "Only train/val here; test is for the final report"; exit 2 ;; esac
  uv run --no-sync --with "transformers==5.24.0" --with "sentence-transformers==6.3.0" \
    --with torchvision --with pillow python -m development.evaluation.measure_embeddings \
    --split "$split" --output "$RUN_DIR" "${MODELS[@]}" "${RESUME[@]}"
done
