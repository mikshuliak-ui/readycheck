#!/usr/bin/env bash
# Serve a free open-weights model on 127.0.0.1:8080 with an OpenAI-compatible API.
# No API key, no account, runs on CPU. Needs: pip install "llama-cpp-python[server]" huggingface_hub
set -euo pipefail
REPO="${READYCHECK_GGUF_REPO:-Qwen/Qwen2.5-3B-Instruct-GGUF}"
FILE="${READYCHECK_GGUF_FILE:-qwen2.5-3b-instruct-q4_k_m.gguf}"
MODELS_DIR="${MODELS_DIR:-$HOME/models}"
mkdir -p "$MODELS_DIR"
if [ ! -f "$MODELS_DIR/$FILE" ]; then
  python -c "from huggingface_hub import hf_hub_download; hf_hub_download('$REPO', '$FILE', local_dir='$MODELS_DIR')"
fi
exec python -m llama_cpp.server \
  --model "$MODELS_DIR/$FILE" \
  --model_alias local-model \
  --host 127.0.0.1 --port 8080 \
  --n_ctx "${N_CTX:-16384}" \
  --n_threads "$(nproc)" \
  --chat_format "${CHAT_FORMAT:-chatml-function-calling}"
