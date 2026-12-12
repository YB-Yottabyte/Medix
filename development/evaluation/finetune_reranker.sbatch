#!/bin/bash
#SBATCH --job-name=medix-finetune
#SBATCH --partition=public
#SBATCH --qos=class
#SBATCH --time=08:00:00
#SBATCH --cpus-per-task=4
#SBATCH --mem=32G
#SBATCH --gres=gpu:1
#SBATCH --output=medix-finetune-%j.out
#SBATCH --error=medix-finetune-%j.err

# Manual submission only. Fine-tunes rerankers on MedVidQA train with Medix's near-miss videos as negatives.
# Input: the rerank-v1 run (train.rerank.jsonl, val.rerank.jsonl) already on Sol.
# MEDIX_FINETUNE_MODELS=comma-separated ids (default: MiniLM-L-6 and bge-reranker-v2-m3; both cached by
#   the earlier rerank job). New models must be cached first on the login node (needs internet):
#   HF_HOME=/scratch/$USER/medix-work/huggingface HF_HUB_DISABLE_XET=1 uv run --no-sync python -m \
#     development.evaluation.finetune_reranker --download-only --models <id> --rerank-dir x --transcripts x --out x
# MEDIX_FINETUNE_LIMIT=60 trains on the first 60 questions only (smoke test, a few minutes).
# MEDIX_FINETUNE_EPOCHS (default 1) and MEDIX_FINETUNE_NEGATIVES (default 15, max 29) for later rounds.
# Time: MiniLM ~15 min, bge-reranker-v2-m3 ~1-2 h (5 folds + final model).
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
SNAPSHOT=results/week1/2026-10-04-final-resource-snapshot-v1/transcript_cache
DEFAULT_TRANSCRIPTS="$PWD/development/evaluation/$SNAPSHOT"
[[ -d "$DEFAULT_TRANSCRIPTS" ]] || DEFAULT_TRANSCRIPTS="$PWD/evaluation/$SNAPSHOT"  # older checkout layout
TRANSCRIPTS="${MEDIX_TRANSCRIPT_CACHE:-$DEFAULT_TRANSCRIPTS}"
RERANK_DIR="${MEDIX_RERANK_DIR:-$PWD/data/performance/rerank-v1}"
OUT="${MEDIX_EVAL_OUTPUT:-$PWD/data/performance/finetune-v1}"
test -d "$TRANSCRIPTS" || fail "transcript folder not found: $TRANSCRIPTS (set MEDIX_TRANSCRIPT_CACHE)"
test -f "$RERANK_DIR/train.rerank.jsonl" || fail "missing $RERANK_DIR/train.rerank.jsonl (set MEDIX_RERANK_DIR)"
test -f "$RERANK_DIR/val.rerank.jsonl" || fail "missing $RERANK_DIR/val.rerank.jsonl (set MEDIX_RERANK_DIR)"
command -v uv >/dev/null || fail "uv not on PATH"
nvidia-smi -L >&2 || fail "no GPU visible"
echo "Setup OK: rerank=$RERANK_DIR transcripts=$TRANSCRIPTS out=$OUT" >&2
MODELS=()
if [[ -n "${MEDIX_FINETUNE_MODELS:-}" ]]; then MODELS=(--models "$MEDIX_FINETUNE_MODELS"); fi
LIMIT=()
if [[ -n "${MEDIX_FINETUNE_LIMIT:-}" ]]; then LIMIT=(--limit "$MEDIX_FINETUNE_LIMIT" --folds 2); fi
uv run --no-sync python -m development.evaluation.finetune_reranker \
  --rerank-dir "$RERANK_DIR" --transcripts "$TRANSCRIPTS" --out "$OUT" --save-final \
  --epochs "${MEDIX_FINETUNE_EPOCHS:-1}" --negatives "${MEDIX_FINETUNE_NEGATIVES:-15}" \
  "${MODELS[@]}" "${LIMIT[@]}"
