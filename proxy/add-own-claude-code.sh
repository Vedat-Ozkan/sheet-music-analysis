#!/usr/bin/env bash
set -euo pipefail

KEPT="$HOME/.config/sheet-music-analysis/own-test-address"
ADDRESS=$(< "$KEPT")

claude mcp remove --scope user sheet-music-ours >/dev/null 2>&1 || true
claude mcp add-json --scope user sheet-music-ours "{\"type\":\"http\",\"url\":\"$ADDRESS\"}" >/dev/null
echo "Claude Code on this PC now has the server sheet-music-ours at our private address; new sessions use it."
