#!/usr/bin/env bash
# Run the Chromium integration scenario against marked, provisioned demo banks.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH=src LLM_PROVIDER=mock LLM_API_KEY='' HF_HUB_OFFLINE=1
: "${DATABASE_URL:?Export the host demo DATABASE_URL from TWO_BANK_DEMO.md}"
: "${DIRECTORY_DATABASE_URL:?Export the host bank directory URL}"
: "${BANK_DATABASE_URLS:?Export the host bank runtime URLs}"
: "${MERIDIAN_MFA_KEY:=$(.venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')}"
export MERIDIAN_MFA_KEY
: "${MERIDIAN_CONNECTOR_KEYS:=$(.venv/bin/python -c 'import json; from cryptography.fernet import Fernet; print(json.dumps({"bank-a":[Fernet.generate_key().decode()],"bank-b":[Fernet.generate_key().decode()]}))')}"
export MERIDIAN_CONNECTOR_KEYS
export MERIDIAN_CONNECTOR_DEV_ORIGINS='{"bank-a":["http://127.0.0.1:8911"],"bank-b":["http://127.0.0.1:8912"]}'
export MERIDIAN_TEST_A_TOKEN="$(openssl rand -hex 32)"
export MERIDIAN_INTEGRATIONS_E2E=1
export MERIDIAN_CONFIG_JOBS_E2E=1
work="$(mktemp -d)"
chmod 700 "$work"
export MERIDIAN_BROWSER_SNAPSHOT="$work/connector.json"
.venv/bin/python - <<'PY'
import json, os
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from meridian.demo.directory import require_marked_databases
from meridian.demo.fixtures import BANKS
url = make_url(os.environ['DATABASE_URL'])
admin = create_engine(url.set(database='meridian_demo_directory'))
require_marked_databases(admin, ['meridian_demo_directory', *(b.database for b in BANKS.values())])
admin.dispose()
with create_engine(url.set(database=BANKS['bank-a'].database)).connect() as conn:
    prior = conn.execute(text('SELECT configuration,encrypted_secret,configured_by FROM bank_connector')).mappings().one_or_none()
    snapshot = dict(prior) if prior else None
    if snapshot:
        snapshot['encrypted_secret'] = bytes(snapshot['encrypted_secret']).hex() if snapshot['encrypted_secret'] else None
        snapshot['configured_by'] = str(snapshot['configured_by'])
    with open(os.environ['MERIDIAN_BROWSER_SNAPSHOT'], 'w') as file:
        json.dump(snapshot, file)
PY
api_pid= web_pid= bank_pid= worker_pid=
cleanup() {
  for pid in "$api_pid" "$web_pid" "$bank_pid" "$worker_pid"; do
    if [[ -n "$pid" ]]; then kill "$pid" 2>/dev/null || true; fi
  done
  .venv/bin/python - <<'PY'
import json, os
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from meridian.demo.fixtures import BANKS
prior = json.load(open(os.environ['MERIDIAN_BROWSER_SNAPSHOT']))
with create_engine(make_url(os.environ['DATABASE_URL']).set(database=BANKS['bank-a'].database)).begin() as conn:
    conn.execute(text('DELETE FROM bank_connector WHERE singleton'))
    if prior:
        conn.execute(text('INSERT INTO bank_connector VALUES (true, CAST(:config AS jsonb), :secret, :employee)'), {'config':json.dumps(prior['configuration']), 'secret':bytes.fromhex(prior['encrypted_secret']) if prior['encrypted_secret'] else None, 'employee':prior['configured_by']})
PY
  rm -rf "$work"
}
trap cleanup EXIT
MERIDIAN_DEMO_BANK_API_TOKEN="$MERIDIAN_TEST_A_TOKEN" .venv/bin/python -m meridian.demo.bank_api bank-a --port 8911 >"$work/bank.log" 2>&1 & bank_pid=$!
.venv/bin/python -m uvicorn meridian.main:app --host 127.0.0.1 --port 8002 --no-access-log --no-proxy-headers >"$work/api.log" 2>&1 & api_pid=$!
.venv/bin/python -m meridian.jobs.worker >"$work/worker.log" 2>&1 & worker_pid=$!
mkdir -p frontend/.next/standalone/.next/static
cp -R frontend/.next/static/. frontend/.next/standalone/.next/static/
MERIDIAN_SESSION_KEY="$(openssl rand -hex 32)" MERIDIAN_WEB_ORIGIN=http://127.0.0.1:3002 MERIDIAN_API_BASE_URL=http://127.0.0.1:8002 PORT=3002 HOSTNAME=127.0.0.1 node frontend/.next/standalone/server.js >"$work/web.log" 2>&1 & web_pid=$!
for attempt in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8002/openapi.json >/dev/null && curl -fsS http://127.0.0.1:3002/overview >/dev/null; then break; fi
  sleep 1
done
(cd frontend && npx playwright test "${MERIDIAN_BROWSER_SPEC:-integrations.spec.ts}")
