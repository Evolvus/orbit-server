#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DATA_DIR="$ROOT_DIR/.minio-data"
LOG_FILE="$ROOT_DIR/.minio.log"
PID_FILE="$ROOT_DIR/.minio.pid"

mkdir -p "$DATA_DIR"

if [[ -f "$PID_FILE" ]]; then
  OLD_PID="$(cat "$PID_FILE" || true)"
  if [[ -n "${OLD_PID}" ]] && kill -0 "$OLD_PID" 2>/dev/null; then
    echo "MinIO already running (pid $OLD_PID)."
    exit 0
  fi
  rm -f "$PID_FILE"
fi

MINIO_BIN="$(command -v minio)"
if [[ -z "$MINIO_BIN" ]]; then
  echo "minio binary not found. Install first: brew tap minio/stable && brew install minio"
  exit 1
fi

nohup env \
  MINIO_ROOT_USER=minioadmin \
  MINIO_ROOT_PASSWORD=minioadmin \
  "$MINIO_BIN" server "$DATA_DIR" --address ":9100" --console-address ":9101" \
  > "$LOG_FILE" 2>&1 &

echo $! > "$PID_FILE"
sleep 1

if kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
  echo "MinIO started (pid $(cat "$PID_FILE"))."
  echo "S3 endpoint: http://127.0.0.1:9100"
  echo "Console: http://127.0.0.1:9101"
  echo "User: minioadmin"
  echo "Password: minioadmin"
else
  echo "Failed to start MinIO. Check $LOG_FILE"
  exit 1
fi
