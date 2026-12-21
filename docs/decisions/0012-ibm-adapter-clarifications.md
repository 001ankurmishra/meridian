# ADR-0012 IBM adapter clarifications

Status: Accepted, approved by Ankur on 2026-12-21.

## Context

[ADR-0011](0011-external-transaction-evaluation.md) fixes the transaction
unit, original filename/one-based data row key, history, metrics and split.
[Preflight](../evaluation/external/IBM-OPEN-QUESTIONS.md) identified three
choices requiring a decision before measurement.

## Decisions and alternatives

1. Restrict units, history and comparator to Payment Currency exactly
   “US Dollar”, observed in both CSVs. Filter before split, preserving
   physical row numbers. Use Amount Paid directly. Per-currency percentiles
   would change ranking. Fixed-rate conversion would introduce external rates.
2. Validate Is Laundering for every input row. Only literal 0 and 1 are
   valid, with 1 positive. Abort on missing or invalid labels. Coercing or
   dropping would mask malformed inputs.
3. Retain precision gain against max(prevalence, amount-only precision)
   on matched support in every paired draw. Reject an amount-only verdict.
   Also report paired gain and interval against amount alone descriptively.

## Consequences

Report excluded count and share. USD-only scope reduces coverage and
representativeness. Stop if support fails the frozen stability requirements.
Reserved transactions supply history only and never receive target scores.
Worlds remain independent. PROTOTYPE, synthetic, REPORTED pending verification.
Results establish no real-world AML detection performance.
