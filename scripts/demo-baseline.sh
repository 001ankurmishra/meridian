#!/usr/bin/env bash
# Run from the repository root after the documented single-bank setup.
set -euo pipefail

cli() {
    docker compose run --rm -T maintenance python -m meridian.identity.cli "$@" </dev/null
}
receipt=$(cli issue dev.senior.analyst.1@meridian.local --ttl 1 --label t01-baseline)
token=$(awk '/^Token:/{print $2}' <<< "$receipt")
token_id=$(awk '/^Token ID:/{print $3}' <<< "$receipt")
trap 'cli revoke "$token_id" >/dev/null' EXIT
api() {
    curl -fsS -H "Authorization: Bearer $token" -H 'Content-Type: application/json' "$@"
}
base="http://127.0.0.1:${MERIDIAN_API_PORT:-8000}"
case_id=$(api "$base/cases" -d '{
  "customer_id":"04544721-686b-5e18-b4ad-1599f66d6cb3",
  "transaction_id":"beafcbac-3048-5134-ae01-fd7585a5ef49",
  "alert_type":"large_transaction",
  "alert_reasons":{"reason":"High value transfer to new beneficiary"}
}' | jq -er .case_id)
printf 'Case ID: %s\n' "$case_id" >&2
api -X POST "$base/cases/$case_id/investigate" | jq -e '.status == "COMPLETE"' >&2
api "$base/cases/$case_id/report" | jq -e '
  ([(.evidence + .applicable_policies)[].evidence_id] | unique) as $ids
  | select(.is_synthetic and ($ids | length > 0)
      and ([.findings[].evidence_ids[]] - $ids | length == 0))
'
