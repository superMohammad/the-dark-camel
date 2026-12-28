#!/usr/bin/env bash
# Launch Ollama with the settings Qwen3-27B-uncensored needs for long agent runs.
# - 131072 token context window (matches model limit)
# - q8_0 KV cache (fits long context in VRAM; needs flash attention)
# - flash attention on
# - keep model loaded forever (no cold starts between sessions)
# - one request at a time (no parallel slots fighting for KV cache)
set -euo pipefail

export OLLAMA_CONTEXT_LENGTH=131072
export OLLAMA_FLASH_ATTENTION=1
export OLLAMA_KV_CACHE_TYPE=q8_0
export OLLAMA_NUM_PARALLEL=1
export OLLAMA_KEEP_ALIVE=-1
export OLLAMA_MAX_LOADED_MODELS=1

echo "[run_qwen] OLLAMA_CONTEXT_LENGTH=$OLLAMA_CONTEXT_LENGTH"
echo "[run_qwen] OLLAMA_KV_CACHE_TYPE=$OLLAMA_KV_CACHE_TYPE"
echo "[run_qwen] OLLAMA_FLASH_ATTENTION=$OLLAMA_FLASH_ATTENTION"
echo "[run_qwen] starting ollama serve ..."
exec ollama serve
