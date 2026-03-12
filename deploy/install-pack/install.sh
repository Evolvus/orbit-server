#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="$ROOT_DIR/.env"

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

prompt() {
  local var_name="$1"
  local label="$2"
  local default_val="${3:-}"
  local secret="${4:-false}"
  local value=""
  if [[ "$secret" == "true" ]]; then
    read -r -s -p "$label [$default_val]: " value
    echo
  else
    read -r -p "$label [$default_val]: " value
  fi
  if [[ -z "$value" ]]; then
    value="$default_val"
  fi
  printf -v "$var_name" '%s' "$value"
}

if [[ ! -f "$ENV_FILE" ]]; then
  ORBIT_DOMAIN="orbit.example.com"
  ACME_EMAIL="admin@example.com"
  CADDY_HTTPS_PORT="443"
  VITE_AZURE_CLIENT_ID=""
  VITE_AZURE_TENANT_ID="common"
  JWT_SECRET="$(openssl rand -hex 24)"
  DEFAULT_ACCEPTED_DOMAINS="evolvus.com,evolvussolutions.com,onmicrosoft.com"
  ALLOW_ANY_DOMAIN="true"
  SMTP_HOST=""
  SMTP_PORT="587"
  SMTP_USERNAME=""
  SMTP_PASSWORD=""
  SMTP_FROM_EMAIL="no-reply@orbit.local"
  SMTP_USE_TLS="true"
  TEAMS_WEBHOOK_URL=""
  MINIO_ROOT_USER="minioadmin"
  MINIO_ROOT_PASSWORD="minioadmin"
  S3_BUCKET="orbit-documents"
  MONGO_DB="evolvus_orbit"
  MINIO_API_PORT="9000"
  MINIO_CONSOLE_PORT="9001"

  echo "Orbit install configuration wizard"
  prompt ORBIT_DOMAIN "Public domain" "$ORBIT_DOMAIN"
  prompt ACME_EMAIL "TLS certificate email" "$ACME_EMAIL"
  prompt VITE_AZURE_CLIENT_ID "Azure App Client ID" "$VITE_AZURE_CLIENT_ID"
  prompt VITE_AZURE_TENANT_ID "Azure Tenant ID (or common)" "$VITE_AZURE_TENANT_ID"
  prompt JWT_SECRET "JWT secret" "$JWT_SECRET" true
  prompt DEFAULT_ACCEPTED_DOMAINS "Accepted domains (comma-separated)" "$DEFAULT_ACCEPTED_DOMAINS"
  prompt ALLOW_ANY_DOMAIN "Allow any domain? (true/false)" "$ALLOW_ANY_DOMAIN"
  prompt SMTP_HOST "SMTP host (optional)" "$SMTP_HOST"
  prompt SMTP_PORT "SMTP port" "$SMTP_PORT"
  prompt SMTP_USERNAME "SMTP username (optional)" "$SMTP_USERNAME"
  prompt SMTP_PASSWORD "SMTP password (optional)" "$SMTP_PASSWORD" true
  prompt SMTP_FROM_EMAIL "SMTP from email" "$SMTP_FROM_EMAIL"
  prompt SMTP_USE_TLS "SMTP use TLS? (true/false)" "$SMTP_USE_TLS"
  prompt TEAMS_WEBHOOK_URL "Teams webhook URL (optional)" "$TEAMS_WEBHOOK_URL"
  prompt MINIO_ROOT_USER "MinIO root user" "$MINIO_ROOT_USER"
  prompt MINIO_ROOT_PASSWORD "MinIO root password" "$MINIO_ROOT_PASSWORD" true
  prompt S3_BUCKET "S3 bucket name" "$S3_BUCKET"
  prompt MONGO_DB "Mongo DB name" "$MONGO_DB"
  prompt CADDY_HTTPS_PORT "HTTPS port" "$CADDY_HTTPS_PORT"
  prompt MINIO_API_PORT "MinIO API port" "$MINIO_API_PORT"
  prompt MINIO_CONSOLE_PORT "MinIO console port" "$MINIO_CONSOLE_PORT"

  ORBIT_PORTAL_BASE_URL="https://${ORBIT_DOMAIN}"
  VITE_AZURE_REDIRECT_URI="https://${ORBIT_DOMAIN}"

  cat > "$ENV_FILE" <<EOF
ORBIT_DOMAIN=$ORBIT_DOMAIN
ACME_EMAIL=$ACME_EMAIL
CADDY_HTTPS_PORT=$CADDY_HTTPS_PORT
ORBIT_PORTAL_BASE_URL=$ORBIT_PORTAL_BASE_URL

VITE_AZURE_CLIENT_ID=$VITE_AZURE_CLIENT_ID
VITE_AZURE_TENANT_ID=$VITE_AZURE_TENANT_ID
VITE_AZURE_REDIRECT_URI=$VITE_AZURE_REDIRECT_URI

MONGO_DB=$MONGO_DB
JWT_SECRET=$JWT_SECRET
JWT_EXPIRES_HOURS=12
DEFAULT_ACCEPTED_DOMAINS=$DEFAULT_ACCEPTED_DOMAINS
ALLOW_ANY_DOMAIN=$ALLOW_ANY_DOMAIN

SMTP_HOST=$SMTP_HOST
SMTP_PORT=$SMTP_PORT
SMTP_USERNAME=$SMTP_USERNAME
SMTP_PASSWORD=$SMTP_PASSWORD
SMTP_FROM_EMAIL=$SMTP_FROM_EMAIL
SMTP_USE_TLS=$SMTP_USE_TLS
TEAMS_WEBHOOK_URL=$TEAMS_WEBHOOK_URL

MINIO_ROOT_USER=$MINIO_ROOT_USER
MINIO_ROOT_PASSWORD=$MINIO_ROOT_PASSWORD
S3_REGION=us-east-1
S3_BUCKET=$S3_BUCKET
MINIO_API_PORT=$MINIO_API_PORT
MINIO_CONSOLE_PORT=$MINIO_CONSOLE_PORT
EOF

  echo "Created $ENV_FILE"
fi

cd "$ROOT_DIR"
docker compose --env-file "$ENV_FILE" up -d

echo
echo "Orbit started."
echo "Portal: https://$(grep '^ORBIT_DOMAIN=' "$ENV_FILE" | cut -d '=' -f2)"
echo "MinIO Console: http://localhost:$(grep '^MINIO_CONSOLE_PORT=' "$ENV_FILE" | cut -d '=' -f2)"
