#!/usr/bin/env bash
# Create a merchant and print credentials once.
# Usage:
#   ./scripts/create_merchant.sh
#   ./scripts/create_merchant.sh xconnect
#   ./scripts/create_merchant.sh xconnect --reset-password
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
USERNAME="${1:-xconnect}"
shift || true

if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi

PYTHON="$ROOT/.venv/bin/python"
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="python3"
fi

cd "$ROOT/titanpay"
exec "$PYTHON" manage.py create_merchant --username "$USERNAME" "$@"
