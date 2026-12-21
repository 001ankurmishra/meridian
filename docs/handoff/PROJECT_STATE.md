# Project state · 2026-12-21

Local feature/ext-eval-2 from origin/main 3b6be49. No merge or deployment.
Runtime and database permissions match the base. PROTOTYPE, synthetic app,
human review only. MockProvider remains the draft provider.

ADR-0011 froze the protocol in 57f3151 before data access. See
[measurements](../EVALUATION.md#measured-results-and-limits) and the
[aggregate export](../evaluation/external/transaction-signals-v1.json).
9,884 of 9,994 selected SynthAML alerts scored. Every velocity gain
interval included zero. Both IBM Small runs are complete. The independent review
pack contains no labels and its proposed scoring specification is unexecuted.

Guarded suite on 2026-12-21: 1,193 baseline and 1,198 final passes,
five warnings each. Five new tests cover boundaries, runtime isolation,
SQL parity, aggregate metrics and synthetic streaming export. Ruff and
mypy passed. pip-audit found no known vulnerabilities. The disposable
test DB was torn down. Raw CSVs remain ignored under scratch/ext2/.

IBM continuation · REPORTED, synthetic PROTOTYPE. [Results](../evaluation/external/IBM-RESULTS.md)
show ranking value for amount deviation at 5% in both worlds. Velocity
showed no demonstrated value. No real-world AML detection performance
established. Independent retrieval review remains pending. Suite 1,205
passed with five warnings. Offline pip-audit could not complete.
