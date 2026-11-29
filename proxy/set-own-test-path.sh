#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

KEPT="$HOME/.config/sheet-music-analysis/own-test-address"
SECRET=$(openssl rand -hex 16)

mkdir -p "$(dirname "$KEPT")"
(umask 077 && printf 'https://mcp.sheetmusicanalysis.com/own/%s/mcp\n' "$SECRET" > "$KEPT.new")
printf %s "$SECRET" | npx wrangler@4 secret put OWN_TEST_PATH -c proxy/wrangler.jsonc
mv "$KEPT.new" "$KEPT"
echo "The Worker holds a new private address for our own tests. It is not printed here; open $(wslpath -w "$KEPT") in Notepad to copy it into claude.ai."
