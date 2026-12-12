#!/bin/bash
#SBATCH --job-name=medix-llm-picker
#SBATCH --partition=public
#SBATCH --qos=class
#SBATCH --time=08:00:00
#SBATCH --cpus-per-task=4
#SBATCH --mem=32G
#SBATCH --gres=gpu:1
#SBATCH --output=medix-llm-picker-%j.out
#SBATCH --error=medix-llm-picker-%j.err

# Manual submission only. Asks Qwen (Ollama) to pick the best of the learned selector's top 5 videos.
# Input: the *.top5.jsonl files from `llm_picker prepare` (made locally), copied to MEDIX_PICKER_DIR.
# MEDIX_SELECTION_SPLITS=val (default, ~10 min) | train (~2-4 h) | val,train
# MEDIX_PICKER_LIMIT=20 runs only the first 20 questions (smoke test).
# MEDIX_PICKER_K=5 (default) or 10: how many of the selector's top videos the LLM chooses from.
# MEDIX_PICKER_THINK=1: reasoning on (much slower, ~20-60 s/question; output *.think.jsonl).
# Ollama: starts its own server on this GPU node. Set MEDIX_PICKER_URL to use a server that is
# already running instead. MEDIX_OLLAMA_MODELS = where the model was pulled (default /scratch/$USER/ollama-models).
# MEDIX_OLLAMA_MODULE = Ollama module (default ollama/0.40.13).
# Re-submitting continues where it stopped (finished questions are skipped).
set -euo pipefail
module purge
module load mamba/latest
source activate medix
cd "${MEDIX_PROJECT_ROOT:-$HOME/Medix}"
fail() { echo "SETUP ERROR: $*" >&2; exit 1; }

SNAPSHOT=results/week1/2026-10-04-final-resource-snapshot-v1/transcript_cache
DEFAULT_TRANSCRIPTS="$PWD/development/evaluation/$SNAPSHOT"
[[ -d "$DEFAULT_TRANSCRIPTS" ]] || DEFAULT_TRANSCRIPTS="$PWD/evaluation/$SNAPSHOT"  # older checkout layout
TRANSCRIPTS="${MEDIX_TRANSCRIPT_CACHE:-$DEFAULT_TRANSCRIPTS}"
PICKER_DIR="${MEDIX_PICKER_DIR:-$PWD/development/evaluation/results/llm_picker_v1}"
MODEL="${MEDIX_PICKER_MODEL:-qwen3.6:27b}"
test -d "$TRANSCRIPTS" || fail "transcript folder not found: $TRANSCRIPTS (set MEDIX_TRANSCRIPT_CACHE)"
test -d "$PICKER_DIR" || fail "picker folder not found: $PICKER_DIR (copy the *.top5.jsonl files there)"
command -v uv >/dev/null || fail "uv not on PATH"

source development/evaluation/start_ollama.sh
echo "Setup OK: $MODEL at $URL, transcripts=$TRANSCRIPTS" >&2

K="${MEDIX_PICKER_K:-5}"
case "$K" in 5) SUFFIX="llm" ;; 10) SUFFIX="top10.llm" ;; *) fail "MEDIX_PICKER_K must be 5 or 10" ;; esac
THINK=()
if [[ "${MEDIX_PICKER_THINK:-0}" == 1 ]]; then THINK=(--think --timeout 900); SUFFIX="$SUFFIX.think"; fi
LIMIT=()
if [[ -n "${MEDIX_PICKER_LIMIT:-}" ]]; then LIMIT=(--limit "$MEDIX_PICKER_LIMIT"); fi
IFS=',' read -r -a SPLIT_LIST <<< "${MEDIX_SELECTION_SPLITS:-val}"
for split in "${SPLIT_LIST[@]}"; do
  case "$split" in train|val) ;; *) echo "Only train/val here; test is for the final report"; exit 2 ;; esac
  test -f "$PICKER_DIR/$split.top$K.jsonl" || fail "missing $PICKER_DIR/$split.top$K.jsonl"
  uv run --no-sync python -m development.evaluation.llm_picker run \
    --input "$PICKER_DIR/$split.top$K.jsonl" --transcripts "$TRANSCRIPTS" \
    --url "$URL" --model "$MODEL" --out "$PICKER_DIR/$split.$SUFFIX.jsonl" "${LIMIT[@]}" "${THINK[@]}"
done
