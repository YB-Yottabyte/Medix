#!/bin/bash
#SBATCH --job-name=medix-trec
#SBATCH --partition=public
#SBATCH --qos=class
#SBATCH --time=02:00:00
#SBATCH --cpus-per-task=4
#SBATCH --mem=16G
#SBATCH --output=medix-trec-%j.out
#SBATCH --error=medix-trec-%j.err

# Manual submission only. Scores Medix (search, rules, fine-tuned reranker, selector v2, gate) on the
# 52 TREC 2024 MedVidQA questions, where judges marked every relevant video. No LLM, no API key, no GPU.
#
# Step 1 is NOT in this job: captions and titles need internet. Run it first on a login node (or your
# laptop, then copy data/trec2024 to Sol). It is slow on purpose (3 s between requests, about 1.5-2 h for
# ~1,700 videos) and stops by itself if YouTube refuses requests; re-run later and it continues:
#   uv run --no-sync python -m development.evaluation.trec_medvidqa fetch --work data/trec2024 \
#     --reuse-transcripts development/evaluation/results/week1/2026-10-04-final-resource-snapshot-v1/transcript_cache
#
# Then: sbatch development/evaluation/trec_medvidqa.sbatch   (about 15-30 min on CPU)
# MEDIX_TREC_LIMIT=3 runs the first 3 questions only (smoke test). MEDIX_EVAL_RESUME=1 continues a run.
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
WORK="${MEDIX_TREC_WORK:-$PWD/data/trec2024}"
OUT="${MEDIX_EVAL_OUTPUT:-$PWD/data/performance/trec2024-v1}"
test -f "$WORK/catalog.json" || fail "missing $WORK/catalog.json: run the fetch step first (see top of this file)"
test -d "$WORK/transcripts" || fail "missing $WORK/transcripts"
test -f data/models/medvidqa-reranker-minilm-v1/config.json || \
  fail "fine-tuned reranker not in data/models/medvidqa-reranker-minilm-v1 (copy from data/performance/finetune-v1/models/ms-marco-MiniLM-L-6-v2)"
command -v uv >/dev/null || fail "uv not on PATH"
echo "Setup OK: work=$WORK out=$OUT" >&2
EXTRA=()
if [[ -n "${MEDIX_TREC_LIMIT:-}" ]]; then EXTRA+=(--limit "$MEDIX_TREC_LIMIT"); fi
if [[ "${MEDIX_EVAL_RESUME:-0}" == 1 ]]; then EXTRA+=(--resume); fi
uv run --no-sync python -m development.evaluation.trec_medvidqa run --work "$WORK" --out "$OUT" --device cpu "${EXTRA[@]}"
