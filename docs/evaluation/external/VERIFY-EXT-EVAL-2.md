# Verify External Evaluation 2

REPORTED · PROTOTYPE · synthetic. No real-world AML detection performance established.
Run all commands in zsh on macOS from the repository root with the locked .venv,
cached model and Docker test image. Keep shell tracing off. No evaluation
command is required. Do not open reserved rows.

## Check the snapshot

```zsh
git status --short
git branch --show-current
git log --oneline 3b6be49..HEAD
git merge-base --is-ancestor f017fda HEAD && echo ancestor
```

SEEN THIS SESSION — clean status prints nothing, branch feature/ext-eval-2,
log includes f017fda through 57f3151 and newer housekeeping commits,
and the last command prints ancestor.

## Test in the disposable database

Use the same shell throughout. These commands take test URLs only from
the tracked CI configuration. Keep the demo database separate.

```zsh
docker compose -f docker-compose.test.yml up -d --wait --pull never
source <(sed -nE 's/^ +((APP_|LOADER_)?DATABASE_URL): (.*)$/export \1="\3"/p' .github/workflows/ci.yml)
export HF_HUB_OFFLINE=1
.venv/bin/alembic upgrade head
.venv/bin/python -m pytest -q tests --tb=no
.venv/bin/ruff check .
.venv/bin/mypy src/
docker compose -f docker-compose.test.yml down -v
unset DATABASE_URL APP_DATABASE_URL LOADER_DATABASE_URL HF_HUB_OFFLINE
```

SEEN THIS SESSION — healthy test container, migration exits successfully,
All checks passed! and no mypy issues in 130 source files.
TAKEN FROM EARLIER REPORT — 1,205 tests before the new consistency test.
Always run the teardown even if a check fails. It removes disposable data.

## Security checks

Run pip-audit only on an internet-connected machine.

```zsh
.venv/bin/pip-audit
gitleaks git --redact --no-banner --log-opts='3b6be49..HEAD'
```

TAKEN FROM EARLIER REPORT — latest offline audit was incomplete. A prior
successful audit printed “No known vulnerabilities found”. Require fresh
online output and exit zero. If findings appear, record package, version,
advisory and available fix, assess exposure and retest a separate fix.
SEEN THIS SESSION — gitleaks printed “no leaks found”.

## Inputs and internal consistency

```zsh
git check-ignore scratch/ext2/{HI,LI}-Small_Trans.csv
git ls-files scratch/
shasum -a 256 scratch/ext2/{HI,LI}-Small_Trans.csv
.venv/bin/python src/meridian/evaluation/external/check_ext2.py
```

SEEN THIS SESSION — both paths ignored, no tracked scratch files.
TAKEN FROM EARLIER REPORT — compare the first column to these local hashes
and worlds.HI.sha256 / worlds.LI.sha256 in transaction-signals-ibm-v1.json.

- HI: b19d39f515523373f991b689c07e11e7b0b95c17a2c27a87d91584ae16c5b040
- LI: f7a9940339c78b5d1476071505b5867c0f5319640b9c4279d13f531bf965319d

These hashes do not verify publisher provenance.
SEEN THIS SESSION — PASS lines, eight SKIPPED lines and no FAIL.
Four skips concern unavailable signals and four concern IBM per-class
cluster counts. Total clusters cannot prove the minimum per class.
The script checks internal consistency only. It cannot establish whether
the numbers are correct or independently reproduce the bootstrap.

## Read the headline results

TAKEN FROM EARLIER REPORT — examples below use worlds.HI.amount_deviation
in transaction-signals-ibm-v1.json. Substitute LI or transaction_velocity.
For transaction-signals-v1.json use SynthAML.transaction_velocity,
with coverage directly under SynthAML. Array indices start at zero.

|Relative JSON key|HI amount example|
|---|---|
|verdict / verdicts|adds ranking value at 5% / decisions at 1%, 5%, 10%|
|coverage|89.882% of selected targets|
|signal.ap / amount.ap|0.001172 / 0.001213|
|signal.auc / amount.auc|0.523369 / 0.686022|
|signal.lift[1]|2.914 times prevalence|
|ci95_signal_auc_amount_auc_gain_1_5_10[0]|AUC interval 0.470313–0.590134|
|ci95_signal_auc_amount_auc_gain_1_5_10[3]|5% gain interval 0.000994–0.002055|

## What would make me distrust this result?

Stop if hashes differ, a check fails, the result depends on a changed
budget or direction, or anyone treats a skip as proof. Question claims
about all currencies, customers or real outcomes. Around 63% of rows
were excluded, account histories are short and the labels are synthetic.
A gain at one review budget cannot establish better overall ranking.
