# ADR-0011 External transaction evaluation v1

Proposed and reviewed 2026-12-21. Status: Accepted (maintainer: Ankur, 2026-12-21)

Freeze before data access. Every result includes this protocol commit's full SHA
and input SHA-256s. Offline only, aggregate output only, scratch/ for raw inputs.
PROTOTYPE. No thresholds, composite score, fitting or calibration. Never pool
datasets or worlds. Synthetic dispositions and generator labels establish no
real-world laundering detection performance.

[IBM](https://github.com/IBM/AML-Data) states “CDLA-Sharing-1.0” for data.
[Kaggle release](https://www.kaggle.com/datasets/ealtman2019/ibm-transactions-for-anti-money-laundering-aml):
HI-Small_Trans.csv and LI-Small_Trans.csv only, separate analyses.
Figshare metadata says “CC0” (1.0) for both
[synthetic_alerts.csv](https://api.figshare.com/v2/articles/22396054) and
[synthetic_transactions.csv](https://api.figshare.com/v2/articles/22396057).
Exclude any unverified licence or inaccessible release.

|Source|Signal|Class and reason|
|---|---|---|
|IBM|amount_deviation|PROXY. Sender bank/account replaces customer ownership. About ten days observed versus runtime 90 days.|
|IBM|transaction_velocity|PROXY. Sender bank/account only, no cross-account ownership.|
|IBM|beneficiary_age|UNAVAILABLE. No registration date.|
|SynthAML|amount_deviation|UNAVAILABLE. Standardized log amounts cannot reproduce raw ratios.|
|SynthAML|transaction_velocity|PROXY. Alert history only, no identified trigger.|
|SynthAML|beneficiary_age|UNAVAILABLE. No beneficiary registration.|

IBM unit is a transaction (key = filename slash one-based data row number),
index t its timestamp, label Is Laundering. Use paid amount and currency.
Use available outbound history in [t−90 days,t) for ratio to prior arithmetic
mean. Exclude empty history, missing or mixed currencies and zero mean.
Disclose left censoring throughout. Velocity counts outbound rows in [t−24h,t]
including all ties. Exclude first 24h of world for velocity.
SynthAML unit and cluster = alert ID as supplied, label Report positive vs
Dismiss negative. Use latest debit strictly before alert calendar day as t,
count linked debits in same closed 24h window. Exclude no prior debit or
earliest linked observation less than 24h before t. Amount-only comparator
uses largest standardized size at t (IBM uses index paid amount).
Both signals rank HIGHER first. Count exclusions by reason, never impute.
Unavailable cells have zero evaluable units.

No train/time split because nothing is fitted. UTF-8 SHA-256 of unit key,
first byte <128 selects evaluation, reserve rest untouched as targets.
History uses all observable rows. Report split and scored class counts,
coverage scored/selected, random expectation at scored prevalence and
amount-only on identical support. AP sums precision at each distinct score
cutoff times recall increment. ROC-AUC counts half credit for ties.
At 1%, 5%, 10% of scored units round k up. Report precision, recall,
lift vs prevalence, fractional uniform boundary ties and best/worst tie
bounds. Paired percentile 95% intervals for AUC and budget precision gain
using 2,000 cluster resamples with replacement (sender bank/account or alert
history), seed 20261221. Recompute k, ties, prevalence and strongest baseline
in every draw. Below 30 positive or 30 negative clusters or fewer than 1900
valid draws classify inconclusive. Otherwise per budget “adds ranking value”
only for lower gain bound >0, else “no demonstrated value”. Cell verdict
uses 5% primary, others descriptive. No tuning or cross-source inference.

[IBM adapter clarifications (ADR-0012)](0012-ibm-adapter-clarifications.md)
