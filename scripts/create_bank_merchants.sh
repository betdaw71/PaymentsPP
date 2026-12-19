#!/usr/bin/env bash
# Create brabus, Onyxpay and payscrow and print cabinet + API credentials once.
# On the server, after the app image includes this command:
#   docker compose exec -T app python manage.py create_bank_merchants --check
#   docker compose exec -T app python manage.py create_bank_merchants
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"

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
if [[ "${1:-}" == "--check" ]]; then
  exec "$PYTHON" manage.py create_bank_merchants --check
fi
exec "$PYTHON" manage.py create_bank_merchants
