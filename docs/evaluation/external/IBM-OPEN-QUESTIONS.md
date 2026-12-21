# IBM preflight — REPORTED pending independent verification

Resolved by [ADR-0012](../../decisions/0012-ibm-adapter-clarifications.md) on 2026-12-21. The following is the historical preflight.
Stopped before scoring on feature/ext-eval-2 at d2f3b69.
[ADR-0011](../../decisions/0011-external-transaction-evaluation.md)
57f3151cd8e25b41a794b40cafae1a3115ba2e5f and [IBM instructions](IBM-HOW-TO.md)
were inspected alongside signals_offline.py and transaction_v1.py.

## Decisions needed before measurement

1. **Amount-only ranking across currencies.** The ADR specifies index paid
   amount, identical support and exclusion of missing/mixed currencies for
   the historical ratio. Even when every individual ratio passes, different
   senders can pay in different currencies. Velocity also has no currency
   exclusion. Neither document states whether to rank nominal paid numbers
   across all currencies, restrict matched support to one currency, or
   evaluate separately within payment currencies. These produce different
   review queues and paired gains. The kernel takes one comparable scalar
   per unit. It cannot decide which currency populations to compare.
2. **Target encoding.** The transaction itself is the unit and Is Laundering
   supplies its label. There is no alert aggregation. Neither document
   explicitly maps numeric codes to the positive class. Confirm 1 positive
   and 0 negative against release documentation, or specify the documented
   alternative. Decide whether unexpected values invalidate the file or
   require counted exclusions. Do not infer polarity from frequencies.
3. **Gain intervals.** ADR-0011 and the kernel compare against the stronger
   of prevalence and amount-only in each draw. The requested amount-only
   interval alone is different. Keep the frozen verdict comparator. Clarify
   whether to report an additional descriptive amount-only comparison or
   only the frozen interval.

No option selected. Any protocol amendment requires a Proposed ADR-0012
before measurement. No ADR status changed.

## Frozen scope for each independent world

- Transaction key is filename/one-based data row. Select SHA-256 first byte
  below 128. All observable rows supply history, reserved targets stay unscored.
- Amount deviation is PROXY because sender bank/account replaces customer
  and about ten days cover only part of [t−90 days,t). Exclude empty history,
  missing/mixed currencies and zero mean.
- Velocity is PROXY because sender accounts lack cross-account ownership.
  Count [t−24h,t] including ties and exclude the world's first 24 hours.
- Beneficiary age is UNAVAILABLE because registration dates are absent.
- Rank higher first. Use fractional boundary ties and bounds, 1/5/10%
  budgets (5% primary), 2,000 paired sender-cluster draws, seed 20261221.
  Apply the frozen support and lower-bound rules. No pooling or fitting.

## Local files

Both files were ignored by .gitignore line 40 and untracked. Initial status
was clean. Locally computed sizes and SHA-256 follow.

|File|Bytes|SHA-256|
|---|---:|---|
|HI-Small_Trans.csv|475664283|b19d39f515523373f991b689c07e11e7b0b95c17a2c27a87d91584ae16c5b040|
|LI-Small_Trans.csv|650422357|f7a9940339c78b5d1476071505b5867c0f5319640b9c4279d13f531bf965319d|

Both positional headers, with inferred parsing types from five rows each:
Timestamp (YYYY/MM/DD HH:MM, minute precision), From Bank (text ID),
Account (sender text ID), To Bank (text ID), Account (recipient text ID),
Amount Received (decimal), Receiving Currency (text), Amount Paid (decimal),
Payment Currency (text), Payment Format (text), Is Laundering (integer).
CSV has no declared dtypes. Preserve duplicate Account positions.

Publisher checksum not independently verified. No local publisher size
comparison available. Release notices not checked. Possible temporal and
label artefacts remain unassessed. PROTOTYPE only. Synthetic data establish
no real-world AML detection performance.
