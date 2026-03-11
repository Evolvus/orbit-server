#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT_DIR/.env.orbit"

if [[ ! -f "$ENV_FILE" ]]; then
  cp "$ROOT_DIR/.env.orbit.example" "$ENV_FILE"
  echo "Created $ENV_FILE from template."
  echo "Update secrets/config before exposing publicly."
fi

cd "$ROOT_DIR"
docker compose -f docker-compose.orbit.yml --env-file "$ENV_FILE" up -d --build

echo
echo "Orbit stack is starting."
echo "Portal: http://localhost:${ORBIT_PORTAL_PORT:-80}"
echo "MinIO Console: http://localhost:${MINIO_CONSOLE_PORT:-9001}"

