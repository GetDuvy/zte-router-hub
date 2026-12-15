#!/usr/bin/env bash
set -euo pipefail

MOCK=false
PORT=8000

usage() {
  cat <<'EOF'
Usage: ./scripts/start.sh [--mock] [--port PORT]

Options:
  --mock         Run in mock mode using synthetic XML fixtures (isolated under data/mock/)
  --port PORT    HTTP port to bind on 127.0.0.1 (default: 8000)
  -h, --help     Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --mock)
      MOCK=true
      shift
      ;;
    --port)
      if [[ $# -lt 2 ]]; then
        echo "Error: --port requires a value" >&2
        exit 1
      fi
      PORT="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
BACKEND_DIR="$REPO_ROOT/backend"
FRONTEND_DIST="$REPO_ROOT/frontend/dist/index.html"

if [[ ! -f "$FRONTEND_DIST" ]]; then
  echo "Warning: Built frontend not found at $FRONTEND_DIST. API and /mcp will still start, but '/' SPA UI requires 'cd frontend && npm install && npm run build'." >&2
fi

if [[ "$MOCK" == "true" ]]; then
  export ZTE_MOCK="true"
  echo "Starting ZTE Router Hub in MOCK mode on http://127.0.0.1:$PORT"
else
  echo "Starting ZTE Router Hub on http://127.0.0.1:$PORT"
fi

cd "$BACKEND_DIR"
exec uv run uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
