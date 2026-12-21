# External Evaluation 2 open issues

REPORTED · PROTOTYPE · synthetic. No real-world AML detection performance established.

1. IBM velocity ROC-AUC was below 0.5 (HI 0.2544, LI 0.3427). Preserve
   the frozen direction. Any change requires its own Proposed ADR and
   prospective confirmation on reserved units. No sign flip after measurement.
2. Amount deviation had lower AP and ROC-AUC than amount-only in both
   worlds (LI ROC-AUC 0.4527), yet passed at the 5% and 10% budgets.
3. Kaggle release notices remain unchecked and publisher checksums unverified.
4. The offline pip-audit was incomplete. An online check remains pending.
5. Independent retrieval review remains pending.

## Manual probe, 11 queries, seeded synthetic data

This was a manual probe, not a benchmark. On seeded synthetic cases, name
screening missed typo, reordered-name, hyphen, accent, Cyrillic, zero-width
character and middle-name variants. Policy search answered topics absent from
its four documents, including splitting payments, a crypto mixer and
trade-based laundering. It was silent on a Hindi query about a sudden large
transfer. These observations are limited to this probe and do not change
runtime rules, thresholds or evaluation results.
