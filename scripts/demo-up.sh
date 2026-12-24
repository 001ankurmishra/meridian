#!/usr/bin/env bash
# Build, provision and launch the synthetic two-bank workspace without resetting data.
set -euo pipefail
cd "$(dirname "$0")/.."
test -f .env || cp .env.example .env
bash scripts/demo-bank-config.sh
compose() { docker compose --env-file .env --env-file .env.banks -f docker-compose.yml -f docker-compose.banks.yml "$@"; }
# Reuse the pinned model in an existing application image when available.
if docker image inspect meridian-prototype:local >/dev/null 2>&1; then
    docker tag meridian-prototype:local meridian-model-cache:local
    compose build --build-arg MERIDIAN_MODEL_CACHE_IMAGE=meridian-model-cache:local app
    compose build frontend
else
    compose build app frontend
fi
compose up -d --wait db
compose run --rm -T maintenance python -m meridian.demo.provision provision
compose run --rm -T maintenance python -m meridian.demo.provision verify
compose up -d --wait app frontend
# Sidecars must join the current app network namespace after an app restart.
compose up -d --wait --force-recreate --no-deps worker bank-api-a bank-api-b
uv sync --frozen
set -a
source .env
source .env.banks
set +a
export DATABASE_URL="postgresql+psycopg://meridian_user:${MERIDIAN_DB_PASSWORD:-meridian_pass}@127.0.0.1:${MERIDIAN_DB_PORT:-5432}/meridian_db"
export PYTHONPATH=src
.venv/bin/python scripts/demo-employees.py --api "http://127.0.0.1:${MERIDIAN_API_PORT:-8000}"
.venv/bin/python scripts/demo-configure-connectors.py --api "http://127.0.0.1:${MERIDIAN_API_PORT:-8000}"
printf '%s\n' 'Meridian: http://127.0.0.1:3000/overview'
