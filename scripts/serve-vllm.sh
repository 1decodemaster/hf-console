#!/usr/bin/env bash
# Serve a locally-downloaded model with vLLM (docker) using the base-model recipe.
#
# Default: thinkingmachines/Inkling-2-Mini (NVFP4/MXFP8 MoE, 19 GB) with its
# official recipe:
#   --tensor-parallel-size 1
#   --reasoning-parser inkling
#   --speculative-config dspark (7 tokens, probabilistic; uses local mtp.safetensors)
#
# NOTE: ccore/Inkling-2-Mini-3D-Coder (the LoRA fine-tune) CANNOT be served by
# vLLM — its merged checkpoint ships BF16 expert weights and vLLM's Inkling2
# implementation requires NVFP4/MXFP8 experts declared in hf_quant_config.json
# (which that repo lacks). Use llama.cpp with its GGUF instead, or serve this
# base model.
# Usage:
#   ./scripts/serve-vllm.sh                 # start (detached) with defaults
#   ./scripts/serve-vllm.sh stop            # stop the container
#   ./scripts/serve-vllm.sh logs            # tail container logs
#   MODEL_DIR=... SERVED_NAME=... ./scripts/serve-vllm.sh
set -euo pipefail

MODEL_DIR="${MODEL_DIR:-/trunk/ai/huggingface/models/thinkingmachines/Inkling-2-Mini}"
CONTAINER="${CONTAINER:-inkling-vllm}"
PORT="${PORT:-8000}"
GPU="${GPU:-0}"                       # TP=1 per recipe -> single GPU (72GB)
TP="${TP:-1}"
SERVED_NAME="${SERVED_NAME:-thinkingmachines/Inkling-2-Mini}"
MAX_LEN="${MAX_LEN:-120000}"          # largest single-sequence len that fits GPU 0's
                                      # KV pool (measured 126,026 tokens); model max
                                      # is 1M but the pool can't hold it. Output cap:
                                      # send max_tokens = 60000 per request.
IMAGE="${IMAGE:-vllm/vllm-openai:nightly}"

case "${1:-start}" in
  stop)   docker stop "$CONTAINER" && docker rm "$CONTAINER" || true; exit 0 ;;
  logs)   exec docker logs -f "$CONTAINER" ;;
  status) docker ps -a --filter "name=$CONTAINER" ;; 
esac

if [[ ! -f "$MODEL_DIR/config.json" ]]; then
  echo "✗ $MODEL_DIR/config.json not found — is the model fully downloaded?" >&2
  exit 1
fi

docker rm -f "$CONTAINER" 2>/dev/null || true

# Base recipe (thinkingmachines/Inkling-2-Mini) applied to the local fine-tune:
docker run -d --name "$CONTAINER" \
  --restart unless-stopped \
  --gpus "\"device=$GPU\"" \
  --privileged --ipc=host \
  -p "$PORT:8000" \
  -v "$MODEL_DIR":/models/model:ro \
  -e HF_HUB_OFFLINE=1 \
  "$IMAGE" \
  /models/model \
  --served-model-name "$SERVED_NAME" \
  --tensor-parallel-size "$TP" \
  --max-model-len "$MAX_LEN" \
  --reasoning-parser inkling \
  --enable-auto-tool-choice \
  --tool-call-parser inkling \
  --speculative-config '{"method":"dspark","num_speculative_tokens":7,"draft_sample_method":"probabilistic"}'

echo
echo "→ $CONTAINER starting on :$PORT (GPU $GPU, TP=$TP)"
echo "  logs:   docker logs -f $CONTAINER"
echo "  test:   curl localhost:$PORT/v1/models"
echo "  OpenAI: base_url=http://$(tailscale ip -4 2>/dev/null || echo localhost):$PORT/v1"
