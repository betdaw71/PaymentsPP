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

rm -rf "${TMPDIR:-/tmp}/chrome-offer-pdf"
mkdir -p "${TMPDIR:-/tmp}/chrome-crash"
status=0
timeout 90 "$CHROME" --headless --disable-gpu --no-pdf-header-footer --no-sandbox \
  --crash-dumps-dir="${TMPDIR:-/tmp}/chrome-crash" \
  --user-data-dir="${TMPDIR:-/tmp}/chrome-offer-pdf" \
  --print-to-pdf="$OUT" "file://$HTML" || status=$?
# Chrome often writes the PDF and then stays on the DevTools port until timeout.
if [[ $status -eq 124 && -s "$OUT" ]]; then
  status=0
fi
if [[ $status -ne 0 ]]; then
  exit $status
fi

echo "Wrote $OUT ($(wc -c <"$OUT" | tr -d ' ') bytes)"
