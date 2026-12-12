# Sourced by the Sol batch scripts that need Qwen. Sets URL to a running Ollama server with $MODEL.
# MEDIX_PICKER_URL: use a server that is already running instead of starting one on this GPU node.
# MEDIX_OLLAMA_MODULE (default ollama/0.40.13), MEDIX_OLLAMA_MODELS (default /scratch/$USER/ollama-models;
# the Qwen 3.6 pull on Sol is in ~/.ollama-sol/models).
URL="${MEDIX_PICKER_URL:-}"
if [[ -z "$URL" ]]; then
  module load "${MEDIX_OLLAMA_MODULE:-ollama/0.40.13}" || fail "could not load ${MEDIX_OLLAMA_MODULE:-ollama/0.40.13} (module avail ollama; set MEDIX_OLLAMA_MODULE)"
  command -v ollama >/dev/null || fail "ollama not found after module load, or set MEDIX_PICKER_URL"
  PORT=$((20000 + SLURM_JOB_ID % 20000))
  export OLLAMA_HOST="127.0.0.1:$PORT"
  export OLLAMA_MODELS="${MEDIX_OLLAMA_MODELS:-/scratch/$USER/ollama-models}"
  export OLLAMA_NUM_PARALLEL=4 OLLAMA_KEEP_ALIVE=-1
  test -d "$OLLAMA_MODELS" || fail "Ollama model folder not found: $OLLAMA_MODELS (set MEDIX_OLLAMA_MODELS)"
  ollama serve > "ollama-$SLURM_JOB_ID.log" 2>&1 &
  OLLAMA_PID=$!
  trap 'kill $OLLAMA_PID 2>/dev/null || true' EXIT
  URL="http://$OLLAMA_HOST"
  for _ in $(seq 60); do curl -sf "$URL/api/tags" >/dev/null && break; sleep 2; done
  curl -sf "$URL/api/tags" >/dev/null || fail "Ollama did not start; see ollama-$SLURM_JOB_ID.log"
fi
curl -sf "$URL/api/tags" | grep -q "\"$MODEL\"" || fail "model $MODEL not on the Ollama server at $URL (set MEDIX_OLLAMA_MODELS=\$HOME/.ollama-sol/models?)"
