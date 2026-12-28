#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

echo "==> Pulling latest changes..."
git pull --ff-only

echo "==> Rebuilding images (--no-cache)..."
docker compose build --no-cache "$@"

echo "==> Recreating containers..."
docker compose up -d --force-recreate "$@"

echo "==> Status:"
docker compose ps
