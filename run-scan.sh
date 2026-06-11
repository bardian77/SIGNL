#!/usr/bin/env bash
# signl scan runner — invoked by cron every 15 minutes.
#
# Loads ~/kalshi-signl/.env, runs scanner.scan_and_push() which fetches every
# watchlist market, runs sentiment + risk, and pushes one Telegram message per
# market. Output is appended to /tmp/signl-last-scan.log. Never exits non-zero
# so cron stays quiet.

set +e
set -u

ROOT="$HOME/kalshi-signl"
WORKSPACE="$ROOT/sandbox/workspace"
LOG="/tmp/signl-last-scan.log"

if [ -f "$ROOT/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  . "$ROOT/.env"
  set +a
fi

{
  echo "===== signl scan $(date -u +%Y-%m-%dT%H:%M:%SZ) ====="
  cd "$WORKSPACE" || { echo "ERROR: cannot cd to $WORKSPACE"; exit 0; }
  python3 scanner.py scan-and-push
} >>"$LOG" 2>&1

exit 0
