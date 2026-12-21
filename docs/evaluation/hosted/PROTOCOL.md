# Hosted draft evaluation v1

Freeze [ten synthetic packages](packages.json) and the [runner](../../../scripts/evaluate_hosted.py) before any live request. Score one offline mock pass followed by one Groq openai/gpt-oss-20b pass. Only after primary failure, run openai/gpt-oss-120b once as a separately labelled second attempt with identical data and criteria. Never switch automatically.

Each package requires the recorded observation and corresponding deterministic signal, identified by passage ID. Three include an additional velocity observation. Count each required item at most once across both claim lists. Each claim must independently match the source ID, kind, whole text and ordered evidence IDs. A valid draft passes the application validator and has status DRAFT. Abstentions and failures score zero. An unsupported accepted claim fails the entire evaluation.

Pass requires all four conditions together.

- More required items than the mock across 20 possible items.
- At least 9 valid drafts out of 10.
- Zero accepted unsupported claims.
- Median elapsed time strictly below 10 seconds across all ten requests, failures included. Measure from draft invocation to validation return including retries. Exclude between-request quota waits.

Use the shared rolling quota for pacing. Log only measurements and safe status codes. This small template test favors coverage of signals which the mock omits by design. It measures exact extraction, not truth, clinical or financial accuracy, or independent analyst utility.
