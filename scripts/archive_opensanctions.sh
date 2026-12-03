#!/usr/bin/env bash
# Daily OpenSanctions archive (#16), run by the systemd user timer in ops/systemd/.
# 1. save today's dated copy (no credentials needed: anonymous `latest` exports)
# 2. push the archive to S3 if 1Password/AWS credentials are available in this environment; otherwise log
#    that the push is pending (`make push-archive` later catches up, since s3 sync is incremental).
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p logs
log="logs/archive_opensanctions.log"
{
  echo "=== $(date -Is) archive start"
  uv run vrisk archive-os
  if [ -n "${OP_SERVICE_ACCOUNT_TOKEN:-}" ] || [ -n "${AWS_ACCESS_KEY_ID:-}" ]; then
    make push-archive && echo "pushed to S3"
  else
    echo "S3 push pending: no credentials in this environment (run: make push-archive)"
  fi
  echo "=== $(date -Is) archive done"
} >>"$log" 2>&1
