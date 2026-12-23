#!/usr/bin/env bash
# Run once from the checkout root. Contains only generated local development credentials.
set -euo pipefail
umask 077
if [[ -e .env.banks ]]; then
    if ! grep -q "^MERIDIAN_MFA_KEY=" .env.banks; then
        printf "MERIDIAN_MFA_KEY=%s\n" "$(openssl rand -base64 32 | tr "/+" "_-")" >> .env.banks
    fi
    printf '%s\n' 'Using existing .env.banks'
else
dir=$(openssl rand -hex 32)
a=$(openssl rand -hex 32)
b=$(openssl rand -hex 32)
mfa=$(openssl rand -base64 32 | tr "/+" "_-")
cat > .env.banks <<EOF
DIRECTORY_DATABASE_URL=postgresql+psycopg://meridian_demo_directory_runtime:$dir@db:5432/meridian_demo_directory
MERIDIAN_MFA_KEY=$mfa
BANK_DATABASE_URLS='{"bank-a":"postgresql+psycopg://meridian_demo_bank_a_runtime:$a@db:5432/meridian_demo_bank_a","bank-b":"postgresql+psycopg://meridian_demo_bank_b_runtime:$b@db:5432/meridian_demo_bank_b"}'
EOF
printf '%s\n' 'Created private .env.banks'
fi
for key in MERIDIAN_DEMO_SESSION_KEY MERIDIAN_DEMO_A_API_TOKEN MERIDIAN_DEMO_B_API_TOKEN; do
    if ! grep -q "^${key}=" .env.banks; then
        printf '%s=%s\n' "$key" "$(openssl rand -hex 32)" >> .env.banks
    fi
done
if ! grep -q '^MERIDIAN_DEMO_CONNECTOR_KEY=' .env.banks; then
    printf 'MERIDIAN_DEMO_CONNECTOR_KEY=%s\n' "$(openssl rand -base64 32 | tr '/+' '_-')" >> .env.banks
fi

if ! grep -q '^MERIDIAN_CONNECTOR_KEYS=' .env.banks; then
    printf "MERIDIAN_CONNECTOR_KEYS='{\"bank-a\":[\"%s\"],\"bank-b\":[\"%s\"]}'\n" "$(openssl rand -base64 32 | tr '/+' '_-')" "$(openssl rand -base64 32 | tr '/+' '_-')" >> .env.banks
fi
