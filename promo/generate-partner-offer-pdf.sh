#!/usr/bin/env bash
# Regenerate partner commercial offer PDF from partner-offer.html
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
HTML="$DIR/partner-offer.html"
OUT="$DIR/AvaPay-partner-offer.pdf"

CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
if [[ ! -x "$CHROME" ]]; then
  CHROME="$(command -v google-chrome || command -v google-chrome-stable || true)"
fi
if [[ -z "$CHROME" || ! -x "$CHROME" ]]; then
  echo "Google Chrome not found" >&2
  exit 1
fi

timeout 40 "$CHROME" --headless --disable-gpu --no-pdf-header-footer --no-sandbox \
  --crash-dumps-dir="${TMPDIR:-/tmp}/chrome-crash" \
  --user-data-dir="${TMPDIR:-/tmp}/chrome-offer-pdf" \
  --print-to-pdf="$OUT" "file://$HTML" || [[ -s "$OUT" ]]

echo "Wrote $OUT ($(wc -c <"$OUT" | tr -d ' ') bytes)"
