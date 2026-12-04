#!/usr/bin/env bash
# Run the hf-console API server (manual/dev use).
#   HOST=0.0.0.0 PORT=8790 ./scripts/run.sh
#
# NOTE: the deployment of record is the systemd user unit `hf-console.service`
# (enabled with linger). Do NOT use this script to "bring the server up" —
# a manual instance that wins the port race crash-loops the service's
# auto-restart, and this script's default 127.0.0.1 bind silently kills LAN
# access (see docs/progress.md Session 2b).
set -euo pipefail
cd "$(dirname "$0")/.."

# Refuse when the systemd service is already running (it holds :8790).
if systemctl --user is-active --quiet hf-console.service 2>/dev/null; then
  echo "error: hf-console.service is already running — it is the deployment of record." >&2
  echo "  restart it:  systemctl --user restart hf-console" >&2
  echo "  follow logs: journalctl --user -u hf-console -f" >&2
  echo "  dev-run anyway: systemctl --user stop hf-console && ./scripts/run.sh" >&2
  exit 1
fi

exec uv run uvicorn server.main:app \
  --host "${HF_CONSOLE_HOST:-127.0.0.1}" \
  --port "${HF_CONSOLE_PORT:-8790}" \
  "$@"
