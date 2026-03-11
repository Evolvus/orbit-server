Orbit Install Pack
==================

What is included:
- orbit-portal container image
- orbit-server container image
- MongoDB
- MinIO
- Caddy reverse proxy with automatic TLS

Prerequisites:
- Docker Engine / Docker Desktop with Compose v2
- Domain DNS pointed to this server public IP
- Port 443 open inbound

Install:
1) Unzip this install-pack folder.
2) Run:
   ./install.sh
3) Answer prompts (domain, Azure IDs, JWT, etc.).
4) Open:
   https://<your-domain>

Uninstall:
- ./uninstall.sh

Notes:
- MinIO console is available on the configured MinIO console port.
- API and uploads are routed via the same domain under /api and /uploads.

