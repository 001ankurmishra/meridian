# ADR-0013 — Investigation workspace and browser sessions

**Accepted on 2026-12-22** for the local synthetic prototype. The maintainer approved the migration plan, the browser review and removal of Streamlit. This decision extends D1 and D7 of [ADR-0007](0007-authentication-model.md) for the browser session only.

## Context

Investigators need to move between evidence, recorded activity and a human decision without repeatedly entering a credential. The prior interface also fetched a supplementary draft during report retrieval. A hosted provider could spend quota even if the analyst never opened the draft.

## Decision

Use Next.js App Router with React and strict TypeScript. The [shell](../../frontend/src/components/shell.tsx) reads the active UUID from the URL. It keeps observed progress and results in component memory by case, checks the draft run ID and resets the workspace on identity change. A reload loses observations. PostgreSQL and FastAPI remain the source of record. There is no list or assignment administration API.

1. A masked form sends the opaque bearer once in the Authorization header to POST /api/session and clears the input. The [gateway](../../frontend/src/lib/gateway.ts) calls GET /me and returns the verified user ID and role.
2. Only the frontend server holds the separate random 32-byte encryption key. It wraps the token with jose using JWE direct encryption and A256GCM, an audience bound to the configured origin and a 30-minute absolute expiry. The browser receives a host-only HttpOnly, SameSite=Strict session cookie scoped to /api. Secure is required outside local HTTP loopback. Require TLS on nonlocal connections. This prototype supplies no production TLS infrastructure.
3. This recoverable browser envelope is an explicit exception to the hash-only storage rule. The FastAPI token table still holds only hashes. The frontend stores no token database and never forwards the session cookie to FastAPI. It reconstructs the bearer header for each allowlisted request. FastAPI verifies the credential, visibility, role and state. The browser cannot supply the decision actor.
4. Compare Origin exactly on writes, including login, sign-out and draft generation. Reject arbitrary destinations, unsupported paths, extra query parameters and redirects. Responses use private, no-store caching. DELETE /api/session clears the browser cookie. It does not revoke the underlying credential. A 401 requires sign-in again.
5. Only **Generate draft** requests a draft, including during the senior analyst demo. A same-origin POST invokes the existing upstream GET. Keep the deterministic report available when the draft fails or abstains. Only the Python app receives provider configuration.
6. Use 60-second upstream deadlines and 120 seconds for investigation. Never replay writes automatically. Show the request ID when available and advise checking the audit trail after a timeout.

## Alternatives considered

An opaque browser identifier and a server-side session map would avoid recoverable bearer ciphertext on the client. It would introduce process-local session loss on restart or require shared storage. Browser-managed bearer storage would expose a reusable credential to client scripts. A generic forwarding endpoint would widen the set of callable operations. The fixed gateway needs no new data store or FastAPI changes.

## Consequences

A stolen session cookie can be replayed until expiry or invalidation. Anyone holding the key and ciphertext can recover the bearer. HttpOnly does not prevent malicious same-origin code from making authenticated requests. Cookies are shared across ports on one host. Keep the loopback environment trusted and isolate deployments. Rotate the key and revoke exposed tokens through the existing maintenance CLI.

The [runtime contracts](../../frontend/src/lib/contracts.ts) and [browser tests](../../frontend/e2e) must track the actual FastAPI responses, including report, audit and decision responses without declared response models. See [verification and replacement tests](../../frontend/VERIFICATION.md).
