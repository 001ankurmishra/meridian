# IBM Small USD results · PROTOTYPE · REPORTED pending verification

Synthetic data establish no real-world AML detection performance.
[Aggregate results](transaction-signals-ibm-v1.json) · ADR-0011 and ADR-0012.
Counts in pairs are negative / positive. Coverage divides scored by selected.

|World|Total|USD|Excluded non-USD|Selected|Reserved|Empty history|First 24h|
|---|---:|---:|---:|---:|---:|---:|---:|
|HI|5078345|1895172|3183173 (62.681%)|947622 / 946|945638 / 966|95975|208235|
|LI|6924049|2553887|4370162 (63.116%)|1276602 / 743|1275829 / 713|130293|281853|

|World|Cell|Scored|Coverage|Prevalence|AP proxy / paid|Proxy AUC (95% CI)|Paid AUC (95% CI)|5% primary verdict|
|---|---|---|---|---|---|---|---|---|
|HI|amount_deviation PROXY|851941 / 652|89.882%|0.000765|0.001172 / 0.001213|0.523369 (0.470313 to 0.590134)|0.686022 (0.632190 to 0.734479)|adds ranking value|
|HI|transaction_velocity PROXY|739444 / 889|78.047%|0.001201|0.001017 / 0.002277|0.254368 (0.169491 to 0.354469)|0.729769 (0.680849 to 0.767083)|no demonstrated value|
|HI|beneficiary_age UNAVAILABLE|—|—|—|—|—|—|No registration date|
|LI|amount_deviation PROXY|1146436 / 616|89.800%|0.000537|0.000629 / 0.000807|0.452741 (0.399685 to 0.537982)|0.640505 (0.584575 to 0.699637)|adds ranking value|
|LI|transaction_velocity PROXY|994798 / 694|77.934%|0.000697|0.000787 / 0.001136|0.342686 (0.191855 to 0.482952)|0.673521 (0.611845 to 0.729751)|no demonstrated value|
|LI|beneficiary_age UNAVAILABLE|—|—|—|—|—|—|No registration date|

Gains are precision differences in fractions with 95% paired percentile intervals.
Strongest uses max(prevalence, paid precision) within each draw. Paid-only gains
are descriptive. Each cell had 2,000 valid sender-cluster draws, seed 20261221.

|Cell|Budget|k|Precision|Recall|Lift|Paid precision|Gain vs strongest|Gain vs paid|Verdict|
|---|---|---|---|---|---|---|---|---|---|
|HI amount_deviation|1%|8526|0.001877|0.024540|2.454|0.001056|0.000821 (-0.000195 to 0.001710)|0.000821 (-0.000131 to 0.001759)|no demonstrated value|
|HI amount_deviation|5%|42630|0.002228|0.145706|2.914|0.000352|0.001464 (0.000994 to 0.002055)|0.001877 (0.001380 to 0.002481)|adds ranking value|
|HI amount_deviation|10%|85260|0.001490|0.194785|1.948|0.000317|0.000725 (0.000423 to 0.001090)|0.001173 (0.000870 to 0.001538)|adds ranking value|
|HI transaction_velocity|1%|7404|0.001216|0.010124|1.012|0.002161|-0.000945 (-0.003311 to -0.000197)|-0.000945 (-0.003311 to -0.000135)|no demonstrated value|
|HI transaction_velocity|5%|37017|0.001432|0.059618|1.192|0.000594|0.000231 (-0.001212 to 0.000304)|0.000837 (-0.000750 to 0.001027)|no demonstrated value|
|HI transaction_velocity|10%|74034|0.001405|0.116985|1.170|0.000554|0.000204 (-0.001204 to 0.000309)|0.000851 (-0.000610 to 0.001008)|no demonstrated value|
|LI amount_deviation|1%|11471|0.000610|0.011364|1.136|0.000785|-0.000174 (-0.000611 to 0.000291)|-0.000174 (-0.000611 to 0.000348)|no demonstrated value|
|LI amount_deviation|5%|57353|0.001377|0.128247|2.565|0.000244|0.000840 (0.000441 to 0.001270)|0.001133 (0.000757 to 0.001549)|adds ranking value|
|LI amount_deviation|10%|114706|0.000881|0.163961|1.640|0.000218|0.000343 (0.000089 to 0.000617)|0.000663 (0.000418 to 0.000931)|adds ranking value|
|LI transaction_velocity|1%|9955|0.000904|0.012968|1.297|0.000804|0.000100 (-0.001065 to 0.000300)|0.000100 (-0.001065 to 0.000544)|no demonstrated value|
|LI transaction_velocity|5%|49775|0.001547|0.110951|2.219|0.000281|0.000850 (-0.000560 to 0.000914)|0.001266 (-0.000178 to 0.001361)|no demonstrated value|
|LI transaction_velocity|10%|99550|0.001378|0.197637|1.976|0.000321|0.000681 (-0.000580 to 0.000821)|0.001056 (-0.000210 to 0.001213)|no demonstrated value|

Payment Currency exactly US Dollar restricts both history and targets, limiting
representativeness. Sender accounts proxy customer ownership. Roughly ten days
truncate the 90-day amount window. Per-transaction generator labels may have
temporal or label artefacts. Publisher checksums not independently verified.
Kaggle release notices not checked. No pooling or fitting.
