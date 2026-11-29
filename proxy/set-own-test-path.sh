#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

KEPT="$HOME/.config/sheet-music-analysis/own-test-address"
NEW="$KEPT.new"
SECRET=$(openssl rand -hex 16)

mkdir -p "$(dirname "$KEPT")"
trap 'rm -f "$NEW"' EXIT
(umask 077 && printf 'https://mcp.sheetmusicanalysis.com/own/%s/mcp\n' "$SECRET" > "$NEW")
printf %s "$SECRET" | npx wrangler@4 secret put OWN_TEST_PATH -c proxy/wrangler.jsonc
if ! mv "$NEW" "$KEPT"; then
  echo "The Worker now holds a new private address that $(wslpath -w "$KEPT") does not have, so the old address no longer works. Run this script again: it makes a fresh address and gives it to the Worker." >&2
  exit 1
fi
echo "The Worker holds a new private address for our own tests. It is not printed here; open $(wslpath -w "$KEPT") in Notepad to copy it into claude.ai."
