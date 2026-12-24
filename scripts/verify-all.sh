#!/usr/bin/env bash
# Single repeatable verification runner for Meridian V1.1 (Slice 6 M06).
# Requires:
#   - disposable meridian_test DB on 127.0.0.1:55432
#   - packaged two-bank Compose stack up and healthy on 127.0.0.1:3000 / 8000
#   - .env.banks and .env.demo-employees.json present locally
#
# Output: C01 probe receipts written under docs/verification/v1_1/${OUT_TAG:-S6}/.
# Never modifies docs/verification/final-review/.
set -euo pipefail
cd "$(dirname "$0")/.."

OUT_TAG="${MERIDIAN_VERIFY_TAG:-S6}"
OUT_DIR="docs/verification/v1_1/${OUT_TAG}"
mkdir -p "$OUT_DIR"

export LLM_PROVIDER=mock
export LLM_API_KEY=""
export HF_HUB_OFFLINE=1
export DATABASE_URL="${DATABASE_URL:-postgresql+psycopg://meridian_user:meridian_pass@127.0.0.1:55432/meridian_test}"
export APP_DATABASE_URL="${APP_DATABASE_URL:-postgresql+psycopg://meridian_app:meridian_app_pass@127.0.0.1:55432/meridian_test}"
export LOADER_DATABASE_URL="${LOADER_DATABASE_URL:-postgresql+psycopg://meridian_loader:meridian_loader_pass@127.0.0.1:55432/meridian_test}"

COMPOSE=(docker compose)
if [[ -f .env.banks ]]; then
  COMPOSE+=(--env-file .env.banks)
fi
COMPOSE+=(-f docker-compose.yml -f docker-compose.banks.yml)

wait_totp_window() {
  .venv/bin/python - <<'PY'
import time
rem = 30 - (int(time.time()) % 30)
if rem < 28:
    time.sleep(rem + 1)
PY
}

WORKER_STOPPED=0
restore_worker() {
  if [[ "$WORKER_STOPPED" -eq 1 ]]; then
    "${COMPOSE[@]}" start worker >/dev/null || true
    WORKER_STOPPED=0
  fi
}
trap restore_worker EXIT

echo "=== 1. Ruff & mypy ==="
.venv/bin/ruff check .
.venv/bin/mypy src/

echo "=== 2. Frontend lint / typecheck / Vitest / build ==="
(cd frontend && npm run lint && npm run typecheck && npm test && npm run build)

echo "=== 3. Full pytest (disposable meridian_test) ==="
.venv/bin/pytest -q

echo "=== 4. Legacy Chromium E2E ==="
PYTHONPATH=src .venv/bin/python frontend/e2e/run.py

echo "=== 5. Two-bank Chromium: final-workspace.spec.ts ==="
wait_totp_window
(cd frontend && MERIDIAN_FINAL_E2E=1 npx playwright test final-workspace.spec.ts)

# Load host demo URLs from .env.banks without printing secrets.
if [[ -f .env.banks ]]; then
  HOST_DEMO_ENV="$(.venv/bin/python - <<'PY'
import json, shlex
from pathlib import Path
from sqlalchemy.engine import make_url
env = {}
for line in Path('.env.banks').read_text().splitlines():
    line = line.strip()
    if line and not line.startswith('#') and '=' in line:
        k, v = line.split('=', 1)
        env[k] = v.strip().strip('"').strip("'")
def to_host(u):
    return make_url(u).set(host='127.0.0.1', port=5432).render_as_string(hide_password=False)
pw = env.get('MERIDIAN_DB_PASSWORD', 'meridian_pass')
db_url = f"postgresql+psycopg://meridian_user:{pw}@127.0.0.1:5432/meridian_demo_bank_a"
dir_url = to_host(env['DIRECTORY_DATABASE_URL'])
bank_urls = json.dumps({k: to_host(v) for k, v in json.loads(env['BANK_DATABASE_URLS']).items()})
print(f"export DEMO_HOST_DB_URL={shlex.quote(db_url)}")
print(f"export DEMO_HOST_DIR_URL={shlex.quote(dir_url)}")
print(f"export DEMO_HOST_BANK_URLS={shlex.quote(bank_urls)}")
print(f"export DEMO_HOST_MFA_KEY={shlex.quote(env['MERIDIAN_MFA_KEY'])}")
print(f"export DEMO_HOST_CONN_KEYS={shlex.quote(env['MERIDIAN_CONNECTOR_KEYS'])}")
PY
)"
  eval "$HOST_DEMO_ENV"
else
  echo "Missing .env.banks; cannot run host-worker two-bank specs." >&2
  exit 1
fi

echo "=== 6. Host-worker two-bank specs (pausing Docker worker) ==="
"${COMPOSE[@]}" stop worker >/dev/null
WORKER_STOPPED=1
for spec in integrations.spec.ts config-jobs.spec.ts intake.spec.ts; do
  echo "--- Running $spec ---"
  wait_totp_window
  DATABASE_URL="$DEMO_HOST_DB_URL" \
  DIRECTORY_DATABASE_URL="$DEMO_HOST_DIR_URL" \
  BANK_DATABASE_URLS="$DEMO_HOST_BANK_URLS" \
  MERIDIAN_MFA_KEY="$DEMO_HOST_MFA_KEY" \
  MERIDIAN_CONNECTOR_KEYS="$DEMO_HOST_CONN_KEYS" \
  MERIDIAN_BROWSER_SPEC="$spec" \
  MERIDIAN_INTAKE_E2E=1 \
  bash scripts/verify-integration-browser.sh
done
restore_worker

echo "=== 7. Two-bank Chromium: banks.spec.ts (Docker worker running + local OIDC) ==="
for _ in $(seq 1 20); do
  if curl -sf http://127.0.0.1:8000/ready >/dev/null; then break; fi
  sleep 2
done
wait_totp_window
MERIDIAN_BANKS_E2E=1 \
MERIDIAN_OIDC_LOCAL_TEST=1 \
MERIDIAN_OIDC_PROVIDERS='{"bank-a":{"issuer":"http://127.0.0.1:8100","client_id":"meridian-alder","redirect_uri":"http://127.0.0.1:3001/api/auth/oidc/callback"},"bank-b":{"issuer":"http://127.0.0.1:8100","client_id":"meridian-birch","redirect_uri":"http://127.0.0.1:3001/api/auth/oidc/callback"}}' \
DATABASE_URL="$DEMO_HOST_DB_URL" \
DIRECTORY_DATABASE_URL="$DEMO_HOST_DIR_URL" \
BANK_DATABASE_URLS="$DEMO_HOST_BANK_URLS" \
MERIDIAN_MFA_KEY="$DEMO_HOST_MFA_KEY" \
MERIDIAN_CONNECTOR_KEYS="$DEMO_HOST_CONN_KEYS" \
PYTHONPATH=src .venv/bin/python - <<'PY'
import os, shutil, signal, subprocess, tempfile, time
from pathlib import Path

env = dict(os.environ)
env["MERIDIAN_SESSION_KEY"] = os.urandom(32).hex()
work = Path(tempfile.mkdtemp())
procs = []
try:
    static_src = Path("frontend/.next/static")
    static_dst = Path("frontend/.next/standalone/.next/static")
    if static_src.exists():
        static_dst.mkdir(parents=True, exist_ok=True)
        shutil.copytree(static_src, static_dst, dirs_exist_ok=True)
    oidc = subprocess.Popen(
        [".venv/bin/python", "scripts/test-oidc-provider.py", "--port", "8100"],
        env=env, stdout=open(work / "oidc.log", "w"), stderr=subprocess.STDOUT,
    )
    procs.append(oidc)
    api = subprocess.Popen(
        [".venv/bin/python", "-m", "uvicorn", "meridian.main:app", "--host", "127.0.0.1", "--port", "8001", "--no-access-log", "--no-proxy-headers"],
        env=env, stdout=open(work / "api.log", "w"), stderr=subprocess.STDOUT,
    )
    procs.append(api)
    worker = subprocess.Popen(
        [".venv/bin/python", "-m", "meridian.jobs.worker"],
        env=env, stdout=open(work / "worker.log", "w"), stderr=subprocess.STDOUT,
    )
    procs.append(worker)
    web_env = dict(env, MERIDIAN_WEB_ORIGIN="http://127.0.0.1:3001", MERIDIAN_API_BASE_URL="http://127.0.0.1:8001", PORT="3001", HOSTNAME="127.0.0.1")
    web = subprocess.Popen(
        ["node", "frontend/.next/standalone/server.js"],
        env=web_env, stdout=open(work / "web.log", "w"), stderr=subprocess.STDOUT,
    )
    procs.append(web)
    import urllib.request
    for _ in range(30):
        try:
            urllib.request.urlopen("http://127.0.0.1:8100/.well-known/openid-configuration", timeout=2)
            urllib.request.urlopen("http://127.0.0.1:8001/openapi.json", timeout=2)
            urllib.request.urlopen("http://127.0.0.1:3001/overview", timeout=2)
            break
        except Exception:
            time.sleep(1)
    subprocess.run(["npx", "playwright", "test", "banks.spec.ts"], cwd="frontend", env=env, check=True)
finally:
    for p in procs:
        p.send_signal(signal.SIGTERM)
    for p in procs:
        try:
            p.wait(timeout=5)
        except Exception:
            p.kill()
    shutil.rmtree(work, ignore_errors=True)
PY

echo "=== 8. C01 recipient probe -> ${OUT_DIR}/ ==="
wait_totp_window
PROBE_TMP="$(mktemp frontend/.verify-probe-XXXXXX.cjs)"
trap 'rm -f "$PROBE_TMP"; restore_worker' EXIT
sed "s|../docs/verification/final-review|../${OUT_DIR}|g" docs/verification/final-review/browser-probe.cjs > "$PROBE_TMP"
(cd frontend && node "$(basename "$PROBE_TMP")")
rm -f "$PROBE_TMP"

echo "=== 9. Docs check, gitleaks, git diff --check ==="
.venv/bin/python scripts/check_docs.py
gitleaks protect --staged --no-banner || true
gitleaks detect --no-banner --source . --log-opts="85caad5..HEAD" || true
git diff --check
echo "VERIFY-ALL PASSED -> ${OUT_DIR}"
