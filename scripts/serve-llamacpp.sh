#!/usr/bin/env bash
# Serve the ccore/Inkling-2-Mini-3D-Coder fine-tune with llama.cpp (docker).
#
# WHY LLAMA.CPP: the fine-tune's merged checkpoint has BF16 expert weights which
# vLLM's Inkling2 arch rejects (needs NVFP4/MXFP8 — see scripts/serve-vllm.sh).
# The complete Q8_0 GGUF (27.8 GB, byte-verified) + the base's mmproj vision
# projector are already in the local library.
#
# GPU 1 by default so it runs alongside the vLLM server (GPU 0, :8000).
# OpenAI-compatible API on :8001 — published on all interfaces (LAN + tailscale).
#
# Usage:
#   ./scripts/serve-llamacpp.sh            # start (detached)
#   ./scripts/serve-llamacpp.sh stop       # stop + remove
#   ./scripts/serve-llamacpp.sh logs       # tail logs
#   ./scripts/serve-llamacpp.sh status
set -euo pipefail

MODEL_ROOT="${MODEL_ROOT:-/trunk/ai/huggingface/models/ccore/Inkling-2-Mini-3D-Coder}"
GGUF="${GGUF:-$MODEL_ROOT/Q8_0/gguf/Inkling-2-Mini-3D-Coder-Q8_0.gguf}"
MMPROJ="${MMPROJ:-$MODEL_ROOT/mmproj-Inkling-2-Mini-BF16.gguf}"
CONTAINER="${CONTAINER:-inkling-llamacpp}"
PORT="${PORT:-8001}"                  # host port (LAN-accessible)
GPU="${GPU:-1}"                       # vLLM owns GPU 0
CTX="${CTX:-1048576}"                # model max (1M) — hybrid attention keeps KV
                                      # ~32KB/token, fits GPU 1 (~62-64GB total).
                                      # If startup OOMs, drop to 786432/524288.
ALIAS="${ALIAS:-ccore/Inkling-2-Mini-3D-Coder}"
IMAGE="${IMAGE:-ghcr.io/ggml-org/llama.cpp:server-cuda}"

case "${1:-start}" in
  stop)   docker stop "$CONTAINER" && docker rm "$CONTAINER" || true; exit 0 ;;
  logs)   exec docker logs -f "$CONTAINER" ;;
  status) docker ps -a --filter "name=$CONTAINER" ;;
esac

if [[ ! -f "$GGUF" ]]; then
  echo "✗ GGUF not found: $GGUF" >&2
  exit 1
fi

docker rm -f "$CONTAINER" 2>/dev/null || true

ARGS=(-m /models/gguf/Inkling-2-Mini-3D-Coder-Q8_0.gguf
      -ngl 99
      -c "$CTX"
      -np 1
      --jinja
      -n "$((CTX / 2))"                 # default output cap = half of max context
      --host 0.0.0.0 --port 8080
      --alias "$ALIAS"
      --metrics)
if [[ -f "$MMPROJ" ]]; then
  ARGS+=(--mmproj /models/mmproj-Inkling-2-Mini-BF16.gguf)
fi

docker run -d --name "$CONTAINER" \
  --restart unless-stopped \
  --gpus "\"device=$GPU\"" \
  --ipc=host \
  -p "$PORT:8080" \
  -v "$MODEL_ROOT":/models:ro \
  "$IMAGE" \
  "${ARGS[@]}"

echo
echo "→ $CONTAINER starting on :$PORT (GPU $GPU, ctx $CTX)"
echo "  logs:   docker logs -f $CONTAINER"
echo "  test:   curl localhost:$PORT/v1/models"
echo "  OpenAI: base_url=http://<this-host-ip>:$PORT/v1  (LAN + tailscale)"
