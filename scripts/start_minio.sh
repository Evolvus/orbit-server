#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

cd "$ROOT_DIR"
mkdir -p .minio-data
docker compose -f docker-compose.minio.yml up -d
echo "MinIO started."
echo "S3 endpoint: http://127.0.0.1:9000"
echo "Console: http://127.0.0.1:9001"
echo "User: minioadmin"
echo "Password: minioadmin"
