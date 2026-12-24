# Bank integration API (T07 and T08)

The external REST API is versioned under `/v1`. FastAPI publishes the request and response models at [interactive OpenAPI](http://127.0.0.1:8002/docs) and [OpenAPI JSON](http://127.0.0.1:8002/openapi.json) when running the host demo. The authenticated schemas endpoint describes each canonical record type. All financial data in this demo is fictional.

## Authentication and administration

Sign in as a verified bank employee in the existing workspace. Go to **Integrations**, choose the scopes and create a credential for your bank's approved integration identity (server-enforced lifetime `1`–`90` days, optional label). The randomly generated bearer credential appears once. Store it in the bank integration's secure secret store. It cannot be retrieved from the settings list. Rotation issues a replacement and revokes the old credential immediately by default, or keeps an optional `overlap_minutes` grace window (`0`–`60`, never extending the old credential's `expires_at`). Revocation disables subsequent authentication immediately, including any overlapping credential. An already admitted job can finish.

Use the employee's existing authenticated session for management. The external application uses its separate machine bearer credential. The API resolves the bank from the credential's verified directory identity. The same external reference can exist in both banks independently. Do not send bank selectors. A foreign bank identifier in a header has no routing effect. Unknown fields in canonical records are rejected.

The scopes `submit`, `read`, and `investigate` respectively authorize financial intake, bank-local lookup/report retrieval and explicit reinvestigation. Investigation has no human decision authority. Machine credentials are rejected by the employee workspace and its management endpoints. The directory holds the token hash, the integration identity, the employee who issued the credential, granted scopes, optional `label`, `expires_at`, throttled `last_used_at`, and revocation timestamp. The single-bank legacy demo does not issue machine credentials.

## Routes

| Method | External route | Scope |
|---|---|---|
| GET | /v1/schemas | Any valid integration credential |
| POST | /v1/records | submit |
| POST | /v1/alerts | submit (automatic job); investigate also required when legacy investigate flag is true |
| GET | /v1/batches/{batch_id} | read, own integration batches |
| GET | /v1/alerts/{reference} | read |
| GET | /v1/jobs/{job_id} | read |
| GET | /v1/alerts/{reference}/report | read |
| GET | /v1/alerts/{reference}/reports | read |
| GET | /v1/alerts/{reference}/reports/{run_id} | read |
| POST | /v1/alerts/{reference}/investigate | investigate, explicit follow-up on an open case |

The ordinary bank employee endpoint POST `/cases/{case_id}/investigate` returns the previously admitted job or enqueues a job if the case has none. POST `/cases/{case_id}/reinvestigate` explicitly queues a successor to a completed, partial or failed run on an open case. A concurrent queued/running job is returned unchanged. Reports include configuration and policy versions, coverage and evidence references. Earlier completed runs remain addressable by ID.

| Method | Employee management route |
|---|---|
| GET | /integrations |
| GET | /integrations/credentials |
| POST | /integrations/{identity_id}/credentials |
| POST | /integrations/{identity_id}/credentials/{credential_id}/rotate |
| POST | /integrations/{identity_id}/credentials/{credential_id}/revoke |
| POST | /integrations/templates |
| GET | /integrations/activity |
| GET, POST | /integrations/connector |
| POST | /integrations/connector/test |

The management request to create or rotate a credential accepts `{"scopes":["submit","read","investigate"],"lifetime_days":30,"label":"optional"}` (rotation also accepts `"overlap_minutes":0` up to `60`). Revoke takes no parameters beyond the path. The frontend exposes the same actions under the verified session, with the outgoing bank API secret write-only. The existing imports template list also contains JSON mappings.

## Canonical JSON

The required keys and optional fields are specified by [canonical models](../src/meridian/intake/schemas.py), including ISO-8601 timezone-aware timestamps, decimal money, ISO currency codes and external source IDs. Each batch contains 1–5,000 records of the same kind. Individual alert submissions may contain up to three supporting batches, each processed in dependency order (customer, account, transaction). Each batch is transactional. Supporting batches that successfully commit remain available if a later batch or alert fails, with their source receipts. Retry using the same external identifiers. Maximum external HTTP request body is 5 MiB.

Set the host and load a token from your secret store into the shell without printing it. The sample uses the seeded customer and transaction and a new alert reference. Replace the example ref with a bank-generated stable unique reference.

```sh
export MERIDIAN_API=http://127.0.0.1:8002
read -rs MERIDIAN_INTEGRATION_TOKEN
export MERIDIAN_INTEGRATION_TOKEN
curl -sS -H "Authorization: Bearer $MERIDIAN_INTEGRATION_TOKEN" \
  "$MERIDIAN_API/v1/schemas"

curl -sS -X POST -H "Authorization: Bearer $MERIDIAN_INTEGRATION_TOKEN" \
  -H 'Content-Type: application/json' "$MERIDIAN_API/v1/alerts" -d '{
    "alert": {
      "external_id":"DEMO-API-001",
      "customer_external_id":"CUSTOMER-1001",
      "transaction_external_id":"TX-1001",
      "alert_type":"large_transaction",
      "reason":"Fictional transfer review",
      "raised_at":"2026-06-15T13:00:00Z"
    },
    "investigate":true
  }'

# Poll the job_id returned by the submission until a terminal status.
curl -sS -H "Authorization: Bearer $MERIDIAN_INTEGRATION_TOKEN" \
  "$MERIDIAN_API/v1/jobs/$MERIDIAN_JOB_ID"

# On COMPLETED or COMPLETED_WITH_MISSING_DATA:
curl -sS -H "Authorization: Bearer $MERIDIAN_INTEGRATION_TOKEN" \
  "$MERIDIAN_API/v1/alerts/DEMO-API-001/report"
```

The example success response below illustrates the receipt shape with sample UUIDs. The actual UUIDs and investigation status come from the server. An identical replay has `created:0` and `duplicates:1` and the same case ID. Replaying the exact canonical `ALERT-1001` fixture from either file or software likewise returns the existing bank-local case.

```json
{
  "batch_id": "cb1c83a1-8701-4d6e-a199-76e5396bd320",
  "created": 1,
  "duplicates": 0,
  "errors": [],
  "records": [{
    "row": 2, "external_id": "DEMO-API-001",
    "internal_id": "790ae8d7-e516-4762-843b-10c0fd1049e3",
    "case_id": "dab836bb-5862-4a48-924d-7b61747b83fc",
    "duplicate": false, "missing": [],
    "job_id": "00000000-0000-0000-0000-000000000003",
    "investigation_status": "QUEUED"
  }],
  "supporting": [],
  "job_id": "00000000-0000-0000-0000-000000000003",
  "investigation_status": "QUEUED"
}
```

Batch submission example (the account and transaction can follow the customer batch using their documented kinds):

```sh
curl -sS -X POST -H "Authorization: Bearer $MERIDIAN_INTEGRATION_TOKEN" \
  -H 'Content-Type: application/json' "$MERIDIAN_API/v1/records" -d '{
    "kind":"customer",
    "records":[{"external_id":"CUST-NEW-001","full_name":"Fictional Customer","kyc_risk_rating":"LOW"}]
  }'
```

## Mapped JSON

A verified employee defines the source field set and destination mapping on the Integrations screen, then confirms it with **Approve mapping**. A JSON template is versioned in the same bank-local mapping registry as CSV/XLSX templates. Identify an approved template by UUID in a batch or alert request. Existing confirmed file templates can also be referenced if their field set matches the JSON objects exactly. The requested record kind must match the template. The server requires exactly the approved set of keys on every mapped row. A schema change requires a new confirmed version. Neither machine input nor the connector silently infers mappings. Source values are parsed through canonical validation after mapping. Raw successful records and source digests are retained under the receipt.

For Alder, an approved transaction mapping can use `paymentRef`, `payerAccount`, `paymentValue`, `paymentCurrency` and `paymentTime`. Birch's corresponding aliases are `transfer_ref`, `debit_acct`, `gross_amt`, `ccy_code` and `booked_at`. Use the approved full header set shown by each simulator's mapping definition in [bank_api.py](../src/meridian/demo/bank_api.py). Include the approved template ID as `template_id` in the JSON request. Omit that field for canonical JSON.

Example mapping error (HTTP 422):

```json
{"detail":{"batch_id":"cb1c83a1-8701-4d6e-a199-76e5396bd320","records":[],"created":0,"duplicates":0,"errors":[{"row":0,"field":"mapping","message":"Payload fields changed; approve a mapping for the new schema"}]}}
```

Other validation errors identify the row and canonical field, such as an amount less than or equal to zero. HTTP 409 returns a receipt with the differing field names when an existing external identifier is submitted with different financial values. HTTP 401 means an invalid, revoked or missing credential, 403 a missing scope, 404 a missing or inaccessible reference, and 413 an oversized request. Failed receipts retain their validation messages, never echo the credential or raw rejected object. Correct the payload and retry. For schema-level malformed requests, the error identifies invalid fields without creating a financial batch.

## REST connector configuration

A bank operator must define approved exact origins in `MERIDIAN_CONNECTOR_ORIGINS` on the Python application. Specify HTTPS scheme, hostname and port for each bank. The employee selects an origin and provides non-redirecting relative endpoint paths, a reference query parameter name, the response records array field and a confirmed mapping template for each endpoint. The response envelope contains a list of records, with an optional coverage declaration on history responses. The history reference identifies the customer whose outgoing transaction history is requested for the `start` and `end` ISO timestamp query parameters, with a half-open interval. There is no implicit claim of coverage simply because an API returns transactions.

The application-only encryption key (Fernet) must be generated securely and kept outside source control. Use the same key across app restarts and protect it separately from bank databases. A bank API bearer token is encrypted in the bank database and is never returned by settings or connection tests. The authentication modes are `bearer` and `none`. For a saved bearer configuration, leaving the credential blank retains it only for the same base URL. When using a different origin, supply its separately issued credential. Disabling a connector stops retrieval; existing local records remain available.

Alder's demo base is `http://127.0.0.1:8911`, reference parameter `number`, record envelope `payments`. Birch's is `http://127.0.0.1:8912`, reference parameter `ref`, record envelope `records_out`. Both use paths `/customer`, `/account`, `/transaction`, `/history`, with distinct approved mapping IDs and separately generated tokens. Example settings (replace template IDs with those approved in your bank):

```json
{
  "configuration": {
    "base_url": "http://127.0.0.1:8911", "enabled": true, "auth": "bearer",
    "endpoints": {
      "transaction": {"path":"/transaction","reference_parameter":"number","records_field":"payments","template_id":"cb1c83a1-8701-4d6e-a199-76e5396bd320"},
      "history": {"path":"/history","reference_parameter":"number","records_field":"payments","template_id":"cb1c83a1-8701-4d6e-a199-76e5396bd320"}
    }
  },
  "secret": "<bank-issued token entered at configuration time>"
}
```

The connector supports customer, account, transaction, history and optional counterparty/customer records. Connection tests return status and count, never the bearer or financial rows. A history result can attest to a subinterval only when it declares its bounds and completeness. In the following synthetic example, the data may cover 60 days within a 90-day requested interval.

```json
{"payments":[],"coverage":{"start":"2026-04-16T12:00:00Z","end":"2026-06-15T12:00:00Z","complete":true}}
```

Retrieval uses local records first for exact IDs and local historical rows as evidence. Without confirmed interval metadata, Meridian requests the configured customer history period (90 days by default) and deduplicates already known records. It records the available local sources, confirmed interval and unconfirmed periods, retrieval failures, and affected or unavailable checks in the run coverage. A connector with incomplete history produces an incomplete report with the usable findings. A bank without a configured connector retains the existing finding-sufficiency status and explicitly displays unknown history coverage. A later supported update can be investigated through a new explicit run. Earlier coverage and report customer snapshots are preserved.

See the [two-bank launch and verification guide](TWO_BANK_DEMO.md#t07--external-bank-integration-api) for setup, test commands and the demo scenarios.


## Background investigation status (T10)

Accepted alerts automatically enqueue a job even without `investigate: true`. The legacy flag continues to require the `investigate` scope when supplied. A credential with `submit` can submit alerts and the automatic checking is part of intake. The `investigate` scope authorizes an explicit subsequent run. `/v1/records` alert batches expose the corresponding `job_id` and `investigation_status` for each accepted record. Repeated alert submissions through file, records or API converge on one logical case and job; the batch receipt is an admission snapshot.

1. `POST /v1/alerts` or `POST /v1/records` returns immediately after the job is committed. A successful 200 intake response includes `job_id` (for alert submission) or per-record identifiers. The response indicates QUEUED or the existing job's current status.
2. With `read` scope, poll `GET /v1/jobs/{job_id}`. It returns the configured version ID, case ID, stage, status, attempt count, timestamps, optional `failure_code`, final `run_id`, and additive coverage fields (`evidence_completeness_status`, `coverage_complete`, `coverage_status`). The same additive fields are included on case job listings, dashboard rows, and employee notifications (alongside `run_id`).
3. On COMPLETED or COMPLETED_WITH_MISSING_DATA retrieve `GET /v1/alerts/{reference}/report`, or use the exact `run_id` at `/v1/alerts/{reference}/reports/{run_id}`. The default report endpoint excludes superseded non-failed runs (via `supersedes_run_id`) and tie-breaks deterministically by `started_at DESC NULLS LAST, investigation_run_id DESC` (returning 422 if ambiguous). The partial state corresponds to `INCOMPLETE_INSUFFICIENT_EVIDENCE` and the report includes coverage limitations, `supplementary_warnings`, and disabled/unavailable check outcomes.
4. FAILED is terminal and includes a bounded diagnostic code. Correct the source data or connector configuration as needed, submit supporting records and explicitly `POST /v1/alerts/{reference}/investigate` with the `investigate` scope to enqueue a follow-up. A queued/running follow-up returns the existing job.

Clients that previously fetched the report immediately after intake must now poll. The report endpoint can return 404 before the first result commits. All status and report queries resolve bank membership from the machine credential. A foreign job identifier returns 404. Employee notifications and settings are available only in the employee workspace.

## Connector reliability and financial record contract (V1.1 M05 / M01)

- **Connector deadlines and retries:** Each outbound bank fetch enforces a `5s` per-attempt deadline and an `8s` total monotonic deadline covering DNS resolution, connection setup, chunked response reading, and retry. `429`/`502`/`503`/`504` responses honour `Retry-After` (seconds or HTTP-date) up to `3s`; delays over `3s` or unparseable values skip retry. Missing `Retry-After` uses a `0.2s` retry delay. Circuit breaker state and egress telemetry are not implemented yet.
- **Pagination:** Responses with truthy `next_page` or `has_more: true` retain returned records, record `partial: true`, force `history.complete = false` (`coverage_percent = null`), and add a pagination limitation even if the payload declares `complete: true`.
- **Connection test:** `POST /integrations/connector/test` reports `transport_ok`, `contract_valid`, `contract_reason`, `records`, and `partial` separately alongside `connected` (true only when transport and contract both succeed, including template mapping, canonical validation, non-empty result, and identifier match).
- **Currency precision and unsupported fields:** Zero-decimal ISO 4217 currencies (`BIF`, `CLP`, `DJF`, `GNF`, `ISK`, `JPY`, `KMF`, `KRW`, `PYG`, `RWF`, `UGX`, `UYI`, `VND`, `VUV`, `XAF`, `XOF`, `XPF`) reject fractional amounts across manual, file, API, and connector intake. Three-decimal currencies (`BHD`, `IQD`, `JOD`, `KWD`, `LYD`, `OMR`, `TND`) are rejected as unsupported. Booking time (`booked_at`), transaction status/reversal links (`status`, `reversal_of`), and FX conversion (`fx_rate`) are unsupported and rejected by the canonical schema.
- **Signal abstentions and disclosures:** `REVERSAL`, `RETURN`, and `REFUND` transaction types or non-positive amounts (`<= 0`) in a check's inputs cause that check (`amount deviation`, `transaction velocity`, `beneficiary age`) to abstain with a reason so the run is not `COMPLETE`. Velocity remains a count and discloses mixed currencies; internal self-transfers remain included and disclosed with counts. Same-timestamp boundaries remain strictly before (`<`) for amount deviation and inclusive (`<=`) for transaction velocity.
