"""
Offline unit tests for the OpenSanctions Pairs fidelity evaluation runner.

Uses tiny hand-made synthetic fixtures only (no real names, no network, no DB).
"""

from __future__ import annotations

import ast
import datetime
import gzip
import json
import uuid
from pathlib import Path
from typing import Any

import pytest

from meridian.agents.sanctions.matching import match_customer_against_watchlist
from meridian.agents.sanctions.normalization import (
    NORMALIZATION_VERSION,
    normalize_full_name,
)
from meridian.agents.sanctions.types import (
    LoadedWatchlistVersion,
    NameType,
    ScreeningOutcome,
    WatchlistEntry,
)
from meridian.evaluation.external import opensanctions_pairs as osp


def _make_entity(
    entity_id: str | None,
    names: list[str] | None = None,
    aliases: list[str] | None = None,
    birth_dates: list[str] | None = None,
    extra_props: dict[str, Any] | None = None,
) -> dict[str, Any]:
    props: dict[str, Any] = {}
    if names is not None:
        props["name"] = names
    if aliases is not None:
        props["alias"] = aliases
    if birth_dates is not None:
        props["birthDate"] = birth_dates
    if extra_props:
        props.update(extra_props)
    entity: dict[str, Any] = {"schema": "Person", "properties": props}
    if entity_id is not None:
        entity["id"] = entity_id
    return entity


def _write_gz_jsonl(path: Path, rows: list[dict[str, Any] | str]) -> Path:
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        for row in rows:
            if isinstance(row, str):
                handle.write(row + "\n")
            else:
                handle.write(json.dumps(row) + "\n")
    return path


def test_normalization_equivalence_with_f11_matcher(tmp_path: Path) -> None:
    """Runner prediction agrees with F11 matcher on single-name-vs-list cases."""
    cases = [
        ("Ａｕｒｅｌｉｕｓ　Ｖａｎｃｅ", ["Aurelius Vance"], [], True),
        ("Elena   Rostova", ["Other Name"], ["elena rostova"], True),
        ("Stra\u00dfe Example", ["STRASSE EXAMPLE"], [], True),
        ("Vance Aurelius", ["Aurelius Vance"], [], False),
        ("Aurelius-Vance", ["Aurelius Vance"], [], False),
    ]
    rows: list[dict[str, Any]] = []
    expected_outcomes: list[bool] = []
    for idx, (cust_name, primary, aliases, expected_match) in enumerate(cases):
        entries = [
            WatchlistEntry(
                entry_id=uuid.uuid4(),
                watchlist_name="SYNTH",
                watchlist_version="v1",
                subject_key=f"S-{idx}",
                name_type=NameType.PRIMARY,
                listed_name=p,
                date_of_birth=datetime.date(1980, 1, 1),
            )
            for p in primary
        ] + [
            WatchlistEntry(
                entry_id=uuid.uuid4(),
                watchlist_name="SYNTH",
                watchlist_version="v1",
                subject_key=f"S-{idx}",
                name_type=NameType.ALIAS,
                listed_name=a,
                date_of_birth=datetime.date(1980, 1, 1),
            )
            for a in aliases
        ]
        f11_res = match_customer_against_watchlist(
            customer_name=cust_name,
            customer_dob=datetime.date(1980, 1, 1),
            watchlist=LoadedWatchlistVersion("SYNTH", "v1", tuple(entries)),
        )
        assert (
            f11_res.outcome == ScreeningOutcome.CANDIDATE_MATCHES_FOUND
        ) is expected_match
        assert f11_res.normalization_version == NORMALIZATION_VERSION == "v1"

        rows.append(
            {
                "judgement": "positive" if expected_match else "negative",
                "left": _make_entity(f"L-{idx}", names=[cust_name]),
                "right": _make_entity(f"R-{idx}", names=primary, aliases=aliases),
            }
        )
        expected_outcomes.append(expected_match)

    gz_path = _write_gz_jsonl(tmp_path / "equiv.json.gz", rows)
    result = osp.evaluate_pairs(gz_path, max_sample=100)
    assert result["metrics"]["tp"] == sum(expected_outcomes)
    assert result["metrics"]["tn"] == len(expected_outcomes) - sum(expected_outcomes)
    assert result["metrics"]["fp"] == 0
    assert result["metrics"]["fn"] == 0
    assert result["normalization_version"] == "v1"
    assert normalize_full_name("  A\u00a0B  ") == "a b"


def test_weak_alias_and_caption_not_used(tmp_path: Path) -> None:
    """Only `name` and `alias` properties are extracted; weakAlias/caption ignored."""
    row = {
        "judgement": "positive",
        "left": {
            "id": "L-1",
            "caption": "Synthetic Alpha",
            "properties": {"name": ["Synthetic Alpha"]},
        },
        "right": {
            "id": "R-1",
            "caption": "Synthetic Alpha",
            "properties": {"weakAlias": ["Synthetic Alpha"], "name": ["Other Beta"]},
        },
    }
    gz_path = _write_gz_jsonl(tmp_path / "weak.json.gz", [row])
    result = osp.evaluate_pairs(gz_path)
    assert result["metrics"]["fn"] == 1
    assert result["metrics"]["tp"] == 0


def test_deterministic_sampling_order_independent(tmp_path: Path) -> None:
    """Shuffling input lines yields identical sample manifest hash and selection."""
    rows = [
        {
            "judgement": "positive" if i < 30 else "negative",
            "left": _make_entity(f"L-{i:03d}", names=[f"Alpha {i}"]),
            "right": _make_entity(
                f"R-{i:03d}",
                names=[f"Alpha {i}" if i % 2 == 0 else f"Beta {i}"],
            ),
        }
        for i in range(100)
    ]
    path_a = _write_gz_jsonl(tmp_path / "a.json.gz", rows)
    path_b = _write_gz_jsonl(tmp_path / "b.json.gz", list(reversed(rows)))

    res_a = osp.evaluate_pairs(path_a, max_sample=25)
    res_b = osp.evaluate_pairs(path_b, max_sample=25)

    assert res_a["sampling"]["selected_total"] == 25
    assert res_a["sampling"]["sample_manifest_hash"] == (
        res_b["sampling"]["sample_manifest_hash"]
    )
    assert res_a["pair_key_hashes"] == res_b["pair_key_hashes"]
    assert res_a["metrics"] == res_b["metrics"]


def test_stratification_filtering_malformed_and_duplicates(tmp_path: Path) -> None:
    """Proportional allocation, unsure/other ignored, malformed & dupes counted."""
    rows: list[dict[str, Any] | str] = []
    # 20 unique positives + 80 unique negatives => 20% / 80% split => 2 / 8 for max=10.
    for i in range(20):
        rows.append(
            {
                "judgement": "positive",
                "left": _make_entity(f"P-L-{i}", names=["Syn Match"]),
                "right": _make_entity(f"P-R-{i}", names=["Syn Match"]),
            }
        )
    for i in range(80):
        rows.append(
            {
                "judgement": "negative",
                "left": _make_entity(f"N-L-{i}", names=["Syn Left"]),
                "right": _make_entity(f"N-R-{i}", names=["Syn Right"]),
            }
        )
    # Reversed duplicate of P-L-0 / P-R-0 (same symmetric pair key hash).
    rows.append(
        {
            "judgement": "positive",
            "left": _make_entity("P-R-0", names=["Syn Match"]),
            "right": _make_entity("P-L-0", names=["Syn Match"]),
        }
    )
    # Cross-label duplicate of N-L-0 / N-R-0.
    rows.append(
        {
            "judgement": "positive",
            "left": _make_entity("N-L-0", names=["Syn Left"]),
            "right": _make_entity("N-R-0", names=["Syn Right"]),
        }
    )
    # Ignored labels + malformed + blank + payload fallback.
    rows.append(
        {
            "judgement": "unsure",
            "left": _make_entity("U-1", names=["A"]),
            "right": _make_entity("U-2", names=["B"]),
        }
    )
    rows.append(
        {
            "judgement": "unlisted-secret-label-value",
            "left": _make_entity("O-1", names=["A"]),
            "right": _make_entity("O-2", names=["B"]),
        }
    )
    rows.append("{not valid json")
    rows.append(json.dumps(["not", "a", "dict"]))
    rows.append("   ")
    # Payload fallback (missing entity id on left).
    rows.append(
        {
            "judgement": "negative",
            "left": _make_entity(None, names=["Fallback A"]),
            "right": _make_entity("F-R-1", names=["Fallback B"]),
        }
    )

    gz_path = _write_gz_jsonl(tmp_path / "strat.json.gz", rows)
    result = osp.evaluate_pairs(gz_path, max_sample=10)
    samp = result["sampling"]

    assert samp["population_positive_rows"] == 22
    assert samp["population_negative_rows"] == 81
    assert samp["unique_positive_pair_keys"] == 20
    assert samp["unique_negative_pair_keys"] == 81
    assert samp["duplicate_pair_key_occurrences"] == 2
    assert samp["cross_label_duplicate_count"] == 1
    assert samp["payload_key_fallback_count"] == 1
    assert samp["malformed_lines"] == 2
    assert samp["blank_lines"] == 1
    assert samp["ignored_labels"] == {"other_label": 1, "unsure": 1}
    assert "unlisted-secret-label-value" not in json.dumps(result)
    assert samp["target_positive"] == 2
    assert samp["target_negative"] == 8
    assert samp["selected_total"] == 10


def test_all_six_abstention_reasons_excluded_from_confusion(tmp_path: Path) -> None:
    """Every controlled abstention reason is counted and excluded from TP/FP/FN/TN."""
    rows = [
        {
            "judgement": "positive",
            "left": _make_entity("A1-L", names=[]),
            "right": _make_entity("A1-R", names=[]),
        },
        {
            "judgement": "positive",
            "left": _make_entity("A2-L"),
            "right": _make_entity("A2-R", names=["Valid Name"]),
        },
        {
            "judgement": "negative",
            "left": _make_entity("A3-L", names=["Valid Name"]),
            "right": _make_entity("A3-R", names=[]),
        },
        {
            "judgement": "positive",
            "left": _make_entity("A4-L", names=["\u00a0\u3000"]),
            "right": _make_entity("A4-R", names=["   \t  "]),
        },
        {
            "judgement": "negative",
            "left": _make_entity("A5-L", names=["  "]),
            "right": _make_entity("A5-R", names=["Valid Name"]),
        },
        {
            "judgement": "positive",
            "left": _make_entity("A6-L", names=["Valid Name"]),
            "right": _make_entity("A6-R", names=["\u00a0"]),
        },
        # One scored TP to ensure confusion counts remain exact.
        {
            "judgement": "positive",
            "left": _make_entity("S-L", names=["Sample Match"]),
            "right": _make_entity("S-R", names=["sample match"]),
        },
    ]
    gz_path = _write_gz_jsonl(tmp_path / "abstain.json.gz", rows)
    result = osp.evaluate_pairs(gz_path)

    assert result["metrics"]["scored_total"] == 1
    assert result["metrics"]["tp"] == 1
    assert result["metrics"]["fp"] == 0
    assert result["metrics"]["fn"] == 0
    assert result["metrics"]["tn"] == 0
    assert result["metrics"]["precision"] == 1.0
    assert result["metrics"]["recall"] == 1.0

    abst = result["abstentions"]
    assert abst["total"] == 6
    assert abst["positive"] == 4
    assert abst["negative"] == 2
    for reason in osp.ABSTENTION_REASONS:
        assert abst["by_reason"][reason]["total"] == 1


def test_no_canary_names_dobs_or_ids_in_output_or_schema_inspection(
    tmp_path: Path,
) -> None:
    """Canary synthetic names, DOBs, and entity IDs never appear in outputs."""
    canaries = [
        "CANARY_NAME_XZQ_9182",
        "CANARY_ALIAS_PLM_4412",
        "CANARY_ID_LEFT_7731",
        "CANARY_ID_RIGHT_6629",
        "1977-08-19",
        "1988-03-04",
    ]
    row = {
        "judgement": "positive",
        "left": _make_entity(
            canaries[2],
            names=[canaries[0]],
            birth_dates=[canaries[4]],
        ),
        "right": _make_entity(
            canaries[3],
            names=[canaries[1]],
            birth_dates=[canaries[5]],
        ),
    }
    gz_path = _write_gz_jsonl(tmp_path / "canary.json.gz", [row])

    schema_json = json.dumps(osp.inspect_schema(gz_path, rows=3))
    eval_json = json.dumps(osp.evaluate_pairs(gz_path))

    for canary in canaries:
        assert canary not in schema_json
        assert canary not in eval_json
        assert canary.lower() not in eval_json


def test_script_stratification_fn_diagnostics_and_dob_counts(tmp_path: Path) -> None:
    """Verify script classification, FN miss overlap, and DOB attribute counts."""
    assert osp.classify_script_pair({"alpha beta"}, {"alpha beta"}) == "both_latin_only"
    assert (
        osp.classify_script_pair({"альфа бета"}, {"гамма дельта"}) == "both_non_latin"
    )
    assert osp.classify_script_pair({"alpha"}, {"альфа"}) == "mixed_script_pair"
    assert (
        osp.classify_script_pair({"alpha", "альфа"}, {"альфа"}) == "both_non_latin"
    )
    assert osp.classify_script_pair({"12345"}, {"alpha"}) == "no_alpha"

    rows = [
        # FN: token-order only (also DOB EQUAL)
        {
            "judgement": "positive",
            "left": _make_entity(
                "D-1L", names=["Alpha Beta"], birth_dates=["1990-01-02"]
            ),
            "right": _make_entity(
                "D-1R", names=["Beta Alpha"], birth_dates=["1990-01-02"]
            ),
        },
        # FN: punctuation only (also DOB DIFFERENT)
        {
            "judgement": "positive",
            "left": _make_entity(
                "D-2L", names=["Alpha-Beta"], birth_dates=["1990-01-02"]
            ),
            "right": _make_entity(
                "D-2R", names=["Alpha Beta"], birth_dates=["1991-01-02"]
            ),
        },
        # FN: BOTH token-order AND punctuation (via two aliases; DOB partial)
        {
            "judgement": "positive",
            "left": _make_entity(
                "D-3L",
                names=["Alpha Beta"],
                aliases=["Gamma-Delta"],
                birth_dates=["1990"],
            ),
            "right": _make_entity(
                "D-3R",
                names=["Beta Alpha"],
                aliases=["Gamma Delta"],
                birth_dates=["1990-01-02"],
            ),
        },
        # FN: other miss (mixed script, multi-valued DOB -> NOT_COMPARABLE)
        {
            "judgement": "positive",
            "left": _make_entity(
                "D-4L",
                names=["Alpha"],
                birth_dates=["1990-01-02", "1990-01-03"],
            ),
            "right": _make_entity(
                "D-4R", names=["альфа"], birth_dates=["1990-01-02"]
            ),
        },
    ]
    gz_path = _write_gz_jsonl(tmp_path / "diag.json.gz", rows)
    result = osp.evaluate_pairs(gz_path)

    fn_diag = result["stratification"]["fn_miss_diagnostics"]
    assert fn_diag["total_fn"] == 4
    assert fn_diag["token_order_only_variant"] == 2
    assert fn_diag["punctuation_only_variant"] == 2
    assert fn_diag["both_token_order_and_punctuation"] == 1
    assert fn_diag["token_order_exclusive"] == 1
    assert fn_diag["punctuation_exclusive"] == 1
    assert fn_diag["other_miss"] == 1

    scripts = result["stratification"]["by_script"]
    assert scripts["both_latin_only"]["fn"] == 3
    assert scripts["mixed_script_pair"]["fn"] == 1

    dob = result["dob_comparison"]
    assert dob["overall"] == {"EQUAL": 1, "DIFFERENT": 1, "NOT_COMPARABLE": 2}
    assert dob["not_comparable_reasons"] == {
        "multi_valued": 1,
        "partial_or_unparseable": 1,
    }


def test_import_guard_no_reverse_dependency() -> None:
    """entity_resolution and agents/sanctions must never import opensanctions_pairs."""
    repo_root = Path(__file__).resolve().parent.parent
    protected_dirs = [
        repo_root / "src" / "meridian" / "entity_resolution",
        repo_root / "src" / "meridian" / "agents" / "sanctions",
    ]
    forbidden = ("opensanctions_pairs", "evaluation.external")
    for directory in protected_dirs:
        for py_file in directory.rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        for token in forbidden:
                            assert token not in alias.name, (
                                f"Forbidden import '{alias.name}' in {py_file}"
                            )
                elif isinstance(node, ast.ImportFrom) and node.module:
                    for token in forbidden:
                        assert token not in node.module, (
                            f"Forbidden import from '{node.module}' in {py_file}"
                        )


def test_write_refuses_overwrite_and_cli_inspect_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Output writer refuses overwrite and --inspect-only prints types only."""
    row = {
        "judgement": "positive",
        "left": _make_entity("ID-SECRET", names=["NAME-SECRET"]),
        "right": _make_entity("ID-SECRET-2", names=["NAME-SECRET"]),
    }
    gz_path = _write_gz_jsonl(tmp_path / "cli.json.gz", [row])
    rc = osp.main(["--input", str(gz_path), "--inspect-only"])
    assert rc == 0
    captured = capsys.readouterr()
    assert "ID-SECRET" not in captured.out
    assert "NAME-SECRET" not in captured.out
    parsed_schema = json.loads(captured.out)
    assert parsed_schema[0]["judgement"] == "str"

    out_path = tmp_path / "out.json"
    out_path.write_text("existing", encoding="utf-8")
    rc2 = osp.main(["--input", str(gz_path), "--output", str(out_path)])
    assert rc2 == 2
    assert out_path.read_text(encoding="utf-8") == "existing"

    fresh_out = tmp_path / "fresh.json"
    rc3 = osp.main(["--input", str(gz_path), "--output", str(fresh_out)])
    assert rc3 == 0
    written = json.loads(fresh_out.read_text(encoding="utf-8"))
    assert written["protocol_id"] == osp.PROTOCOL_ID
    assert written["metrics"]["tp"] == 1
    assert len(written["pair_key_hashes"]) == 1
    assert "ID-SECRET" not in fresh_out.read_text(encoding="utf-8")
    assert "NAME-SECRET" not in fresh_out.read_text(encoding="utf-8")
