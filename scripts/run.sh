#!/usr/bin/env bash
# Run the hf-console API server.
#   HOST=0.0.0.0 PORT=8790 ./scripts/run.sh
set -euo pipefail
cd "$(dirname "$0")/.."
exec uv run uvicorn server.main:app \
  --host "${HF_CONSOLE_HOST:-127.0.0.1}" \
  --port "${HF_CONSOLE_PORT:-8790}" \
  "$@"
