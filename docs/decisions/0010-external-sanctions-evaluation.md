# ADR-0010: External Sanctions Evaluation Protocol (OpenSanctions Pairs)

Status: Accepted (maintainer: Ankur, 2026-12-21)
Date: 2026-12-20

## Context

- FACT: F11 (`exact_norm_name_v1`, `NORMALIZATION_VERSION = "v1"`) has only been evaluated against an 8-case / 40-pair synthetic corpus (`docs/EVALUATION.md` §5, ADR-0008 D11).
- FACT: ADR-0008 D1 and D12 prohibit using external, public, or live lists in F11 runtime screening, and require a new ADR plus EXTERNAL license verification before evaluating or using any public list (`docs/decisions/0008-sanctions-watchlist-screening.md`, Consequences).
- FACT: No matcher or normalizer changes are authorized by this ADR; this is an offline, evaluation-only measurement of the existing `exact_norm_name_v1` matching logic and `normalize_full_name()` normalizer.
- EXTERNAL (fetched 2026-12-20): OpenSanctions publishes the flat legacy training pairs archive at `https://data.opensanctions.org/contrib/training/pairs-20251209.json.gz` (verified `HTTP/2 200`, `409,088,814` bytes compressed, `last-modified: Tue, 09 Dec 2025 19:41:10 GMT`).
- EXTERNAL (verbatim license text verified 2026-12-20):
  - From `https://www.opensanctions.org/docs/opensource/pairs.md` (`date_updated: "2026-08-20"`):
    > `* **[pairs.json](https://data.opensanctions.org/contrib/training/pairs-20251209.json.gz)** (2100MB+, line-based JSON, last updated 2025-12-09, [non-commercial use](https://www.opensanctions.org/licensing/))`
  - From `https://www.opensanctions.org/licensing/` footer (linking to `https://creativecommons.org/licenses/by-nc/4.0/`):
    > `The data is licensed under the terms of Creative Commons 4.0 Attribution NonCommercial`

## Decision

Authorize a narrow, **offline evaluation-only exception** to ADR-0008 D1 and D12 solely to measure the existing F11 normalizer and exact-name matching rule on a deterministic sample of `pairs-20251209.json.gz`:

1. **No runtime or database entry:** No external list, entity, or name may enter `src/meridian/agents/`, `watchlist_entries`, `screening_results`, any database table, migration, API route, or UI surface.
2. **No real names committed or logged:** Raw data lives exclusively in the ignored `scratch/` directory (present in both `.gitignore` and `.dockerignore`). Repository files, logs, reports, test fixtures, and the output JSON artifact must contain **no real names, no birth dates, no entity IDs, and no raw rows** — only aggregate counts, metadata, and SHA-256 pair-key hashes.
3. **Non-commercial license boundary (CC BY-NC 4.0):** The dataset is used solely for non-commercial portfolio/research evaluation. No redistribution, mirroring, or commercial use is permitted. The raw archive is not committed or packaged into container images.
4. **No code changes to F11 or ER:** `src/meridian/agents/sanctions/{matching,normalization,types}.py` and `src/meridian/entity_resolution/matching.py` remain unchanged. Dependency direction is strictly `evaluation/external` → `agents.sanctions`; a test guards against reverse imports.
5. **PROTOTYPE tier only:** All measured outputs are `PROTOTYPE` tier. They measure exact normalized-name pair matching fidelity on a sampled snapshot of record-linkage judgments, **not** real-world sanctions screening effectiveness, compliance, recall on production traffic, or AML detection accuracy.
6. **ADR-0008 unchanged:** ADR-0008 text, status, and all runtime F11 rules remain intact.

## Alternatives Considered

- **Skip external evaluation (synthetic corpus only):** preserves strict D12 purity, but leaves F11's exact-match behavior completely unmeasured against realistic spelling, punctuation, token-order, and cross-script variation.
- **Ingest OpenSanctions into `watchlist_entries`:** rejected — violates ADR-0008 D1/D5 (`is_synthetic = true` CHECK), introduces real-person data into the application database, and raises redistribution/compliance concerns.
- **Evaluate a fuzzy/ML matcher alongside `exact_norm_name_v1`:** rejected — out of scope; this ADR authorizes measurement of the existing matcher only.

## Consequences

- Produces one aggregate, name-free evaluation artifact (`docs/evaluation/external/opensanctions-pairs-v1.json`) reproducible from the frozen protocol in `docs/EVALUATION.md`.
- Exposes expected misses of exact matching (typos, transliteration, token reordering, punctuation, nicknames) as honest out-of-scope false negatives, not defects.
- Any future change to F11 matching logic, normalization, or runtime watchlist sources still requires its own separate ADR.
