#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT_DIR/.env.orbit"

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker is not installed or not in PATH."
  echo "Install Docker Desktop and try again."
  exit 1
fi

if ! docker info >/dev/null 2>&1; then
  echo "Docker daemon is not running."
  echo "Start Docker Desktop, wait until it is ready, then run this script again."
  exit 1
fi

if [[ ! -f "$ENV_FILE" ]]; then
  "$ROOT_DIR/scripts/configure-orbit-stack.sh"
else
  if [[ -t 0 ]]; then
    read -r -p "Update Orbit configuration before deploy? (y/N): " UPDATE_ENV
    if [[ "${UPDATE_ENV,,}" == "y" ]]; then
      "$ROOT_DIR/scripts/configure-orbit-stack.sh"
    fi
  fi
fi

cd "$ROOT_DIR"
docker compose -f docker-compose.orbit.yml --env-file "$ENV_FILE" up -d --build

echo
echo "Orbit stack is starting."
echo "Portal: https://${ORBIT_DOMAIN:-localhost}"
echo "MinIO Console: http://localhost:${MINIO_CONSOLE_PORT:-9001}"
