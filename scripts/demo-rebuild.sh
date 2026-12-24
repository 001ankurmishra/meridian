#!/usr/bin/env bash
# Recreate app, worker, and both mock bank APIs together.
# worker, bank-api-a, and bank-api-b use `network_mode: service:app`, so
# recreating `app` alone detaches their loopback network namespace.
set -euo pipefail

COMPOSE=(docker compose)
if [[ -f .env.banks ]]; then
  COMPOSE+=(--env-file .env.banks)
fi
COMPOSE+=(-f docker-compose.yml -f docker-compose.banks.yml)
if [[ "${1:-}" == "--build" ]]; then
  "${COMPOSE[@]}" build app frontend
fi

"${COMPOSE[@]}" up -d --force-recreate --no-deps app
"${COMPOSE[@]}" up -d --force-recreate --no-deps worker bank-api-a bank-api-b
"${COMPOSE[@]}" ps app worker bank-api-a bank-api-b
