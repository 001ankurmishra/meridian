"""
Offline evaluation runner for F11 exact_norm_name_v1 on OpenSanctions Pairs.

Implements the frozen `opensanctions_pairs_v1` protocol (docs/EVALUATION.md)
under proposed ADR-0010 (offline evaluation-only exception to ADR-0008 D1/D12).

Privacy & hygiene guarantees:
- Streams the gzip archive line by line; never loads the full dataset into memory.
- Schema inspection prints only key names and value types (never values).
- Raw names, birth dates, entity IDs, and raw rows are never logged, persisted,
  or returned in the output artifact. Only aggregates and SHA-256 pair-key hashes
  are emitted.
- No database access, no network access, no LLM/provider calls.
- Reuses `normalize_full_name`, `NORMALIZATION_VERSION`, `compare_dob`,
  `DobComparison`, and `MATCHING_RULE_ID` verbatim without copying matcher logic.
"""

from __future__ import annotations

import argparse
import datetime
import gzip
import hashlib
import heapq
import json
import re
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass
from functools import total_ordering
from pathlib import Path
from typing import Any, TextIO

from meridian.agents.sanctions.matching import compare_dob
from meridian.agents.sanctions.normalization import (
    NORMALIZATION_VERSION,
    normalize_full_name,
)
from meridian.agents.sanctions.types import MATCHING_RULE_ID, DobComparison

PROTOCOL_ID = "opensanctions_pairs_v1"
SCRIPT_VERSION = "1.0.0"
PROTOCOL_COMMIT_SHA = "d08a728ee9015ef3c3ac7c6405df783aa721e5fd"
CITATION_CORRECTION_COMMIT_SHA = "0c2cc3eb39f6d71a0ae04a1197af6721d63e3208"
DATASET_URL = (
    "https://data.opensanctions.org/contrib/training/pairs-20251209.json.gz"
)
DATASET_LICENSE = "CC BY-NC 4.0 (non-commercial use only)"
TIER = "PROTOTYPE"
MAX_SAMPLE_DEFAULT = 50_000
VALID_LABELS = frozenset({"positive", "negative"})
MANIFEST_FORMAT = "sha256(newline_join(sorted(f'{label}:{pair_key_hash}')))"

_KEY_PREFIX_ID = "meridian.opensanctions-pairs.v1\x00"
_KEY_PREFIX_PAYLOAD = "meridian.opensanctions-pairs.payload.v1\x00"
_ISO_FULL_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

ABSTENTION_REASONS = (
    "BOTH_NAMES_MISSING",
    "LEFT_NAME_MISSING",
    "RIGHT_NAME_MISSING",
    "BOTH_NAMES_EMPTY_AFTER_NORMALIZATION",
    "LEFT_NAME_EMPTY_AFTER_NORMALIZATION",
    "RIGHT_NAME_EMPTY_AFTER_NORMALIZATION",
)

SCRIPT_CLASSES = (
    "both_latin_only",
    "both_non_latin",
    "mixed_script_pair",
    "no_alpha",
)


@total_ordering
class _ReverseStr:
    """Wrapper inverting string ordering so heapq behaves as a max-heap on hash."""

    __slots__ = ("value",)

    def __init__(self, value: str) -> None:
        self.value = value

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, _ReverseStr):
            return NotImplemented
        return self.value == other.value

    def __lt__(self, other: _ReverseStr) -> bool:
        return self.value > other.value


@dataclass(frozen=True)
class _ParsedPair:
    label: str
    pair_key_hash: str
    used_payload_fallback: bool
    left_names: tuple[str, ...]
    right_names: tuple[str, ...]
    left_birth_dates: tuple[str, ...]
    right_birth_dates: tuple[str, ...]


@dataclass(frozen=True)
class _SelectedPairRecord:
    label: str
    pair_key_hash: str
    bucket: int
    left_names: tuple[str, ...]
    right_names: tuple[str, ...]
    left_birth_dates: tuple[str, ...]
    right_birth_dates: tuple[str, ...]


@dataclass(frozen=True)
class DobParseResult:
    status: str  # "full_date" | "missing" | "multi_valued" | "partial_or_unparseable"
    date: datetime.date | None


def _open_text_stream(path: Path) -> TextIO:
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8")
    return path.open("rt", encoding="utf-8")


def _describe_type(value: Any) -> Any:
    """Return nested key names and Python type names only (never values)."""
    if isinstance(value, dict):
        return {str(k): _describe_type(sub) for k, sub in sorted(value.items())}
    if isinstance(value, list):
        elem_types = sorted({type(item).__name__ for item in value})
        return f"list[{','.join(elem_types)}]"
    return type(value).__name__


def inspect_schema(path: Path, rows: int = 3) -> list[dict[str, Any]]:
    """Inspect only key names and value types for the first `rows` JSON lines."""
    if rows < 0:
        raise ValueError("rows must be non-negative")
    schemas: list[dict[str, Any]] = []
    with _open_text_stream(path) as handle:
        for _ in range(rows):
            line = handle.readline()
            if not line:
                break
            stripped = line.strip()
            if not stripped:
                continue
            parsed = json.loads(stripped)
            described = _describe_type(parsed)
            if isinstance(described, dict):
                schemas.append(described)
            else:
                schemas.append({"__root__": described})
    return schemas


def compute_file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a file using streaming reads."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def compute_pair_key_hash(
    left: dict[str, Any],
    right: dict[str, Any],
) -> tuple[str, bool]:
    """
    Compute the frozen SHA-256 pair key hash (symmetric under entity swap).

    Returns `(hex_digest, used_payload_fallback)`.
    """
    left_id = left.get("id")
    right_id = right.get("id")
    if (
        isinstance(left_id, str)
        and left_id
        and isinstance(right_id, str)
        and right_id
    ):
        first, second = (
            (left_id, right_id) if left_id <= right_id else (right_id, left_id)
        )
        payload = f"{_KEY_PREFIX_ID}{first}\x00{second}".encode("utf-8")
        return hashlib.sha256(payload).hexdigest(), False

    left_json = json.dumps(
        left, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    right_json = json.dumps(
        right, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    first_j, second_j = (
        (left_json, right_json) if left_json <= right_json else (right_json, left_json)
    )
    payload = f"{_KEY_PREFIX_PAYLOAD}{first_j}\x00{second_j}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest(), True


def compute_bucket(pair_key_hash: str, stratum_population: int) -> int:
    """Compute the frozen deterministic selection bucket within a stratum."""
    if stratum_population <= 0:
        raise ValueError("stratum_population must be positive")
    inner_digest = hashlib.sha256(bytes.fromhex(pair_key_hash)).digest()
    return int.from_bytes(inner_digest[:8], "big") % stratum_population


def _extract_property_strings(
    entity: dict[str, Any],
    keys: tuple[str, ...],
) -> tuple[str, ...]:
    props = entity.get("properties")
    if not isinstance(props, dict):
        return ()
    values: list[str] = []
    for key in keys:
        raw = props.get(key)
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, str):
                    values.append(item)
    return tuple(values)


def _classify_label(raw_label: Any) -> str:
    """Map raw label to safe allow-listed bucket without echoing arbitrary text."""
    if not isinstance(raw_label, str):
        return "missing_or_non_str"
    if raw_label in VALID_LABELS:
        return raw_label
    if raw_label == "unsure":
        return "unsure"
    return "other_label"


def _parse_line(line: str, extract_attrs: bool) -> _ParsedPair | str:
    """
    Parse one JSON line.

    Returns `_ParsedPair` for valid positive/negative rows, `"blank"` for empty
    lines, `"malformed"` for invalid JSON or structure, or an allow-listed
    ignored label category (`"unsure"`, `"missing_or_non_str"`, `"other_label"`).
    """
    stripped = line.strip()
    if not stripped:
        return "blank"
    try:
        row = json.loads(stripped)
    except json.JSONDecodeError:
        return "malformed"
    if not isinstance(row, dict):
        return "malformed"

    left = row.get("left")
    right = row.get("right")
    if not isinstance(left, dict) or not isinstance(right, dict):
        return "malformed"

    label_bucket = _classify_label(row.get("judgement"))
    if label_bucket not in VALID_LABELS:
        return label_bucket

    pair_key_hash, used_fallback = compute_pair_key_hash(left, right)
    if extract_attrs:
        left_names = _extract_property_strings(left, ("name", "alias"))
        right_names = _extract_property_strings(right, ("name", "alias"))
        left_dobs = _extract_property_strings(left, ("birthDate",))
        right_dobs = _extract_property_strings(right, ("birthDate",))
    else:
        left_names = ()
        right_names = ()
        left_dobs = ()
        right_dobs = ()

    return _ParsedPair(
        label=label_bucket,
        pair_key_hash=pair_key_hash,
        used_payload_fallback=used_fallback,
        left_names=left_names,
        right_names=right_names,
        left_birth_dates=left_dobs,
        right_birth_dates=right_dobs,
    )


def _side_script_profile(names: set[str]) -> tuple[bool, bool, bool]:
    """Return `(has_alpha, has_latin, has_non_latin)` across normalized names."""
    has_latin = False
    has_non_latin = False
    for text in names:
        for ch in text:
            if not ch.isalpha():
                continue
            if "LATIN" in unicodedata.name(ch, ""):
                has_latin = True
            else:
                has_non_latin = True
            if has_latin and has_non_latin:
                return True, True, True
    return (has_latin or has_non_latin), has_latin, has_non_latin


def classify_script_pair(left_names: set[str], right_names: set[str]) -> str:
    """
    Classify pair scripts via Unicode character names on alphabetic characters.

    Classes match the frozen `opensanctions_pairs_v1` protocol:
    - `no_alpha`: at least one side has no alphabetic characters.
    - `both_latin_only`: all alphabetic characters on both sides contain `"LATIN"`.
    - `mixed_script_pair`: exactly one side is Latin-only and the other has >=1
      non-Latin alphabetic character.
    - `both_non_latin`: both sides contain >=1 non-Latin alphabetic character.
    """
    l_has_alpha, l_has_latin, l_has_non_latin = _side_script_profile(left_names)
    r_has_alpha, r_has_latin, r_has_non_latin = _side_script_profile(right_names)
    if not l_has_alpha or not r_has_alpha:
        return "no_alpha"
    left_latin_only = l_has_latin and not l_has_non_latin
    right_latin_only = r_has_latin and not r_has_non_latin
    if left_latin_only and right_latin_only:
        return "both_latin_only"
    if left_latin_only != right_latin_only:
        return "mixed_script_pair"
    return "both_non_latin"


def _strip_unicode_punctuation_and_collapse(text: str) -> str:
    cleaned = "".join(
        " " if unicodedata.category(ch).startswith("P") else ch for ch in text
    )
    return " ".join(cleaned.split())


def classify_fn_miss(
    norm_left: set[str],
    norm_right: set[str],
) -> tuple[bool, bool]:
    """
    Check frozen exact-miss diagnostics on a false-negative pair.

    Returns `(is_token_order_only_variant, is_punctuation_only_variant)`.
    Since a false negative has `norm_left & norm_right == set()`, any equality
    under token sorting or punctuation removal implies `l != r`.
    """
    left_tokens = {tuple(sorted(name.split())) for name in norm_left}
    right_tokens = {tuple(sorted(name.split())) for name in norm_right}
    token_order_only = bool(left_tokens & right_tokens)

    left_nopunct = {
        s
        for name in norm_left
        if (s := _strip_unicode_punctuation_and_collapse(name))
    }
    right_nopunct = {
        s
        for name in norm_right
        if (s := _strip_unicode_punctuation_and_collapse(name))
    }
    punctuation_only = bool(left_nopunct & right_nopunct)
    return token_order_only, punctuation_only


def parse_single_dob(raw_values: tuple[str, ...]) -> DobParseResult:
    """
    Parse a side's `birthDate` property list without inventing partial dates.
    """
    unique_non_blank = {v.strip() for v in raw_values if v.strip()}
    if not unique_non_blank:
        return DobParseResult(status="missing", date=None)
    if len(unique_non_blank) > 1:
        return DobParseResult(status="multi_valued", date=None)
    candidate = next(iter(unique_non_blank))
    if not _ISO_FULL_DATE_RE.match(candidate):
        return DobParseResult(status="partial_or_unparseable", date=None)
    try:
        parsed_date = datetime.date.fromisoformat(candidate)
    except ValueError:
        return DobParseResult(status="partial_or_unparseable", date=None)
    return DobParseResult(status="full_date", date=parsed_date)


def _abstention_reason(
    raw_left: tuple[str, ...],
    raw_right: tuple[str, ...],
    norm_left: set[str],
    norm_right: set[str],
) -> str | None:
    if not raw_left and not raw_right:
        return "BOTH_NAMES_MISSING"
    if not raw_left:
        return "LEFT_NAME_MISSING"
    if not raw_right:
        return "RIGHT_NAME_MISSING"
    if not norm_left and not norm_right:
        return "BOTH_NAMES_EMPTY_AFTER_NORMALIZATION"
    if not norm_left:
        return "LEFT_NAME_EMPTY_AFTER_NORMALIZATION"
    if not norm_right:
        return "RIGHT_NAME_EMPTY_AFTER_NORMALIZATION"
    return None


def _safe_ratio(num: int, den: int) -> float | None:
    if den == 0:
        return None
    return round(num / den, 6)


def _safe_f1(precision: float | None, recall: float | None) -> float | None:
    if precision is None or recall is None:
        return None
    if precision + recall == 0:
        return None
    return round(2.0 * precision * recall / (precision + recall), 6)


def _compute_targets(
    n_positive: int,
    n_negative: int,
    max_sample: int,
) -> tuple[int, int]:
    total = n_positive + n_negative
    if total <= max_sample:
        return n_positive, n_negative
    target_positive = min(round(max_sample * n_positive / total), n_positive)
    target_negative = min(max_sample - target_positive, n_negative)
    return target_positive, target_negative


def _update_selector(
    heap: list[tuple[int, _ReverseStr, str]],
    selected: dict[str, _SelectedPairRecord],
    target: int,
    record: _SelectedPairRecord,
) -> bool:
    """
    Maintain the `target` smallest `(bucket, pair_key_hash)` unique entries.

    Returns True if `record.pair_key_hash` was already present in `selected`.
    """
    if target <= 0:
        return False
    if record.pair_key_hash in selected:
        return True

    entry_key = (
        -record.bucket,
        _ReverseStr(record.pair_key_hash),
        record.pair_key_hash,
    )
    if len(heap) < target:
        heapq.heappush(heap, entry_key)
        selected[record.pair_key_hash] = record
        return False

    worst_neg_bucket, _worst_rev, worst_hash = heap[0]
    worst_bucket = -worst_neg_bucket
    if (record.bucket, record.pair_key_hash) < (worst_bucket, worst_hash):
        heapq.heapreplace(heap, entry_key)
        del selected[worst_hash]
        selected[record.pair_key_hash] = record
    return False


def evaluate_pairs(
    input_path: Path,
    max_sample: int = MAX_SAMPLE_DEFAULT,
    input_sha256: str | None = None,
) -> dict[str, Any]:
    """
    Execute the frozen two-pass streaming `opensanctions_pairs_v1` evaluation.
    """
    if NORMALIZATION_VERSION != "v1":
        raise RuntimeError(
            f"Expected NORMALIZATION_VERSION 'v1', got '{NORMALIZATION_VERSION}'"
        )
    if max_sample <= 0:
        raise ValueError("max_sample must be positive")

    resolved_sha256 = (
        input_sha256 if input_sha256 is not None else compute_file_sha256(input_path)
    )

    # Pass 1: exact population counts, invalid/ignored counts, duplicate detection.
    n_positive = 0
    n_negative = 0
    blank_lines = 0
    malformed_lines = 0
    ignored_labels: Counter[str] = Counter()
    payload_key_fallback_count = 0
    duplicate_pair_key_occurrences = 0
    cross_label_duplicate_count = 0
    seen_positive: set[bytes] = set()
    seen_negative: set[bytes] = set()

    with _open_text_stream(input_path) as handle:
        for line in handle:
            parsed = _parse_line(line, extract_attrs=False)
            if isinstance(parsed, str):
                if parsed == "blank":
                    blank_lines += 1
                elif parsed == "malformed":
                    malformed_lines += 1
                else:
                    ignored_labels[parsed] += 1
                continue

            if parsed.used_payload_fallback:
                payload_key_fallback_count += 1

            key_bytes = bytes.fromhex(parsed.pair_key_hash)
            if parsed.label == "positive":
                n_positive += 1
                if key_bytes in seen_positive:
                    duplicate_pair_key_occurrences += 1
                elif key_bytes in seen_negative:
                    duplicate_pair_key_occurrences += 1
                    cross_label_duplicate_count += 1
                else:
                    seen_positive.add(key_bytes)
            else:
                n_negative += 1
                if key_bytes in seen_negative:
                    duplicate_pair_key_occurrences += 1
                elif key_bytes in seen_positive:
                    duplicate_pair_key_occurrences += 1
                    cross_label_duplicate_count += 1
                else:
                    seen_negative.add(key_bytes)

    unique_positive = len(seen_positive)
    unique_negative = len(seen_negative)
    seen_positive.clear()
    seen_negative.clear()

    target_positive, target_negative = _compute_targets(
        n_positive, n_negative, max_sample
    )

    # Pass 2: bounded deterministic selection per stratum.
    pos_heap: list[tuple[int, _ReverseStr, str]] = []
    neg_heap: list[tuple[int, _ReverseStr, str]] = []
    pos_selected: dict[str, _SelectedPairRecord] = {}
    neg_selected: dict[str, _SelectedPairRecord] = {}
    duplicate_skipped_in_selector = 0

    with _open_text_stream(input_path) as handle:
        for line in handle:
            parsed = _parse_line(line, extract_attrs=True)
            if not isinstance(parsed, _ParsedPair):
                continue

            if parsed.label == "positive":
                bucket = compute_bucket(parsed.pair_key_hash, n_positive)
                rec = _SelectedPairRecord(
                    label="positive",
                    pair_key_hash=parsed.pair_key_hash,
                    bucket=bucket,
                    left_names=parsed.left_names,
                    right_names=parsed.right_names,
                    left_birth_dates=parsed.left_birth_dates,
                    right_birth_dates=parsed.right_birth_dates,
                )
                if _update_selector(pos_heap, pos_selected, target_positive, rec):
                    duplicate_skipped_in_selector += 1
            else:
                bucket = compute_bucket(parsed.pair_key_hash, n_negative)
                rec = _SelectedPairRecord(
                    label="negative",
                    pair_key_hash=parsed.pair_key_hash,
                    bucket=bucket,
                    left_names=parsed.left_names,
                    right_names=parsed.right_names,
                    left_birth_dates=parsed.left_birth_dates,
                    right_birth_dates=parsed.right_birth_dates,
                )
                if _update_selector(neg_heap, neg_selected, target_negative, rec):
                    duplicate_skipped_in_selector += 1

    # Combine and deterministically order selected records.
    all_selected = sorted(
        [*pos_selected.values(), *neg_selected.values()],
        key=lambda r: (r.label, r.pair_key_hash),
    )

    manifest_lines = sorted(f"{r.label}:{r.pair_key_hash}" for r in all_selected)
    sample_manifest_hash = hashlib.sha256(
        "\n".join(manifest_lines).encode("utf-8")
    ).hexdigest()

    # Score selected sample using reused F11 normalizer and DOB comparator.
    tp = fp = fn = tn = 0
    abstentions_by_reason: dict[str, dict[str, int]] = {
        reason: {"positive": 0, "negative": 0, "total": 0}
        for reason in ABSTENTION_REASONS
    }

    script_counts: dict[str, dict[str, int]] = {
        sc: {
            "tp": 0,
            "fp": 0,
            "fn": 0,
            "tn": 0,
            "abstained_positive": 0,
            "abstained_negative": 0,
        }
        for sc in SCRIPT_CLASSES
    }

    token_order_only_count = 0
    punctuation_only_count = 0
    both_token_order_and_punctuation_count = 0
    other_miss_count = 0

    dob_overall: Counter[str] = Counter()
    dob_by_label: dict[str, Counter[str]] = {
        "positive": Counter(),
        "negative": Counter(),
    }
    dob_by_outcome: dict[str, Counter[str]] = {
        "TP": Counter(),
        "FP": Counter(),
        "FN": Counter(),
        "TN": Counter(),
        "ABSTAINED": Counter(),
    }
    left_dob_statuses: Counter[str] = Counter()
    right_dob_statuses: Counter[str] = Counter()
    dob_not_comparable_reasons: Counter[str] = Counter()

    for rec in all_selected:
        norm_left = {n for s in rec.left_names if (n := normalize_full_name(s))}
        norm_right = {n for s in rec.right_names if (n := normalize_full_name(s))}

        left_dob = parse_single_dob(rec.left_birth_dates)
        right_dob = parse_single_dob(rec.right_birth_dates)
        left_dob_statuses[left_dob.status] += 1
        right_dob_statuses[right_dob.status] += 1
        dob_comp: DobComparison = compare_dob(left_dob.date, right_dob.date)
        dob_overall[dob_comp.value] += 1
        dob_by_label[rec.label][dob_comp.value] += 1

        if dob_comp is DobComparison.NOT_COMPARABLE:
            if left_dob.status == "missing" and right_dob.status == "missing":
                dob_not_comparable_reasons["missing_both"] += 1
            elif left_dob.status == "missing" or right_dob.status == "missing":
                dob_not_comparable_reasons["missing_one"] += 1
            elif (
                left_dob.status == "multi_valued"
                or right_dob.status == "multi_valued"
            ):
                dob_not_comparable_reasons["multi_valued"] += 1
            else:
                dob_not_comparable_reasons["partial_or_unparseable"] += 1

        reason = _abstention_reason(
            rec.left_names, rec.right_names, norm_left, norm_right
        )
        if reason is not None:
            abstentions_by_reason[reason][rec.label] += 1
            abstentions_by_reason[reason]["total"] += 1
            dob_by_outcome["ABSTAINED"][dob_comp.value] += 1
            sc = classify_script_pair(norm_left, norm_right)
            script_counts[sc][f"abstained_{rec.label}"] += 1
            continue

        sc = classify_script_pair(norm_left, norm_right)
        predicted_match = bool(norm_left & norm_right)

        if rec.label == "positive":
            if predicted_match:
                tp += 1
                outcome_key = "TP"
                script_counts[sc]["tp"] += 1
            else:
                fn += 1
                outcome_key = "FN"
                script_counts[sc]["fn"] += 1
                tok_only, punct_only = classify_fn_miss(norm_left, norm_right)
                if tok_only:
                    token_order_only_count += 1
                if punct_only:
                    punctuation_only_count += 1
                if tok_only and punct_only:
                    both_token_order_and_punctuation_count += 1
                if not tok_only and not punct_only:
                    other_miss_count += 1
        else:
            if predicted_match:
                fp += 1
                outcome_key = "FP"
                script_counts[sc]["fp"] += 1
            else:
                tn += 1
                outcome_key = "TN"
                script_counts[sc]["tn"] += 1

        dob_by_outcome[outcome_key][dob_comp.value] += 1

    precision = _safe_ratio(tp, tp + fp)
    recall = _safe_ratio(tp, tp + fn)
    f1_companion = _safe_f1(precision, recall)

    total_abstained = sum(v["total"] for v in abstentions_by_reason.values())
    total_abstained_pos = sum(v["positive"] for v in abstentions_by_reason.values())
    total_abstained_neg = sum(v["negative"] for v in abstentions_by_reason.values())

    script_stratification: dict[str, Any] = {}
    for sc in SCRIPT_CLASSES:
        counts = script_counts[sc]
        sc_pos_scored = counts["tp"] + counts["fn"]
        sc_pred_pos = counts["tp"] + counts["fp"]
        script_stratification[sc] = {
            **counts,
            "non_abstained_positives": sc_pos_scored,
            "precision": _safe_ratio(counts["tp"], sc_pred_pos),
            "recall": _safe_ratio(counts["tp"], sc_pos_scored),
        }

    def _dob_dict(counter: Counter[str]) -> dict[str, int]:
        return {
            DobComparison.EQUAL.value: counter.get(DobComparison.EQUAL.value, 0),
            DobComparison.DIFFERENT.value: counter.get(
                DobComparison.DIFFERENT.value, 0
            ),
            DobComparison.NOT_COMPARABLE.value: counter.get(
                DobComparison.NOT_COMPARABLE.value, 0
            ),
        }

    return {
        "protocol_id": PROTOCOL_ID,
        "tier": TIER,
        "script_version": SCRIPT_VERSION,
        "protocol_commit_sha": PROTOCOL_COMMIT_SHA,
        "citation_correction_commit_sha": CITATION_CORRECTION_COMMIT_SHA,
        "matching_rule_id": MATCHING_RULE_ID,
        "normalization_version": NORMALIZATION_VERSION,
        "dataset": {
            "url": DATASET_URL,
            "filename": input_path.name,
            "sha256": resolved_sha256,
            "license": DATASET_LICENSE,
        },
        "sampling": {
            "max_sample": max_sample,
            "population_positive_rows": n_positive,
            "population_negative_rows": n_negative,
            "unique_positive_pair_keys": unique_positive,
            "unique_negative_pair_keys": unique_negative,
            "blank_lines": blank_lines,
            "malformed_lines": malformed_lines,
            "ignored_labels": dict(sorted(ignored_labels.items())),
            "payload_key_fallback_count": payload_key_fallback_count,
            "duplicate_pair_key_occurrences": duplicate_pair_key_occurrences,
            "cross_label_duplicate_count": cross_label_duplicate_count,
            "duplicate_skipped_in_selector": duplicate_skipped_in_selector,
            "target_positive": target_positive,
            "target_negative": target_negative,
            "selected_positive": len(pos_selected),
            "selected_negative": len(neg_selected),
            "selected_total": len(all_selected),
            "sample_manifest_format": MANIFEST_FORMAT,
            "sample_manifest_hash": sample_manifest_hash,
        },
        "metrics": {
            "scored_total": tp + fp + fn + tn,
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "tn": tn,
            "precision": precision,
            "recall": recall,
            "f1_non_headline_companion_only": f1_companion,
            "f1_note": (
                "Not a headline metric; shown only alongside precision and recall."
            ),
        },
        "abstentions": {
            "total": total_abstained,
            "positive": total_abstained_pos,
            "negative": total_abstained_neg,
            "by_reason": abstentions_by_reason,
        },
        "stratification": {
            "by_script": script_stratification,
            "fn_miss_diagnostics": {
                "total_fn": fn,
                "token_order_only_variant": token_order_only_count,
                "punctuation_only_variant": punctuation_only_count,
                "both_token_order_and_punctuation": (
                    both_token_order_and_punctuation_count
                ),
                "token_order_exclusive": (
                    token_order_only_count - both_token_order_and_punctuation_count
                ),
                "punctuation_exclusive": (
                    punctuation_only_count - both_token_order_and_punctuation_count
                ),
                "other_miss": other_miss_count,
            },
        },
        "dob_comparison": {
            "note": (
                "Attribute only, NOT a matching gate. Evaluated only when both "
                "sides provide a single unambiguous ISO YYYY-MM-DD birthDate."
            ),
            "overall": _dob_dict(dob_overall),
            "by_label": {
                "positive": _dob_dict(dob_by_label["positive"]),
                "negative": _dob_dict(dob_by_label["negative"]),
            },
            "by_outcome": {k: _dob_dict(v) for k, v in dob_by_outcome.items()},
            "left_status_counts": dict(sorted(left_dob_statuses.items())),
            "right_status_counts": dict(sorted(right_dob_statuses.items())),
            "not_comparable_reasons": dict(sorted(dob_not_comparable_reasons.items())),
        },
        "external_reference_non_comparable": {
            "source": "arXiv:2603.11051",
            "v1_abstract_rule_based_f1": 0.9133,
            "v3_body_regression_v1_f1": 0.8580,
            "note": (
                "External reference points only from a different method and pair "
                "definition; reason for v1 vs v3 difference is not established. "
                "Neither figure is a target or pass/fail bar."
            ),
        },
        "pair_key_hashes": [
            {"pair_key_hash": r.pair_key_hash, "label": r.label}
            for r in all_selected
        ],
    }


def _write_result_json(output_path: Path, result: dict[str, Any]) -> None:
    if output_path.exists():
        raise FileExistsError(f"Refusing to overwrite existing file: {output_path}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    # Compact pair_key_hashes lines to keep the artifact readable and modest in size.
    header_payload = {k: v for k, v in result.items() if k != "pair_key_hashes"}
    hashes = result["pair_key_hashes"]
    with output_path.open("wt", encoding="utf-8") as handle:
        serialized_head = json.dumps(header_payload, indent=2, sort_keys=True)
        # Replace trailing closing brace with comma + pair_key_hashes array.
        handle.write(serialized_head[:-2])
        handle.write(',\n  "pair_key_hashes": [\n')
        for idx, item in enumerate(hashes):
            suffix = "," if idx < len(hashes) - 1 else ""
            line = json.dumps(item, separators=(",", ":"), sort_keys=True)
            handle.write(f"    {line}{suffix}\n")
        handle.write("  ]\n}\n")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Offline streaming evaluation of exact_norm_name_v1 on "
            "OpenSanctions Pairs (ADR-0010, PROTOTYPE tier)."
        )
    )
    parser.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Path to pairs-20251209.json.gz (or uncompressed JSONL fixture).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("docs/evaluation/external/opensanctions-pairs-v1.json"),
        help="Destination JSON path (must not already exist).",
    )
    parser.add_argument(
        "--max-sample",
        type=int,
        default=MAX_SAMPLE_DEFAULT,
        help="Maximum stratified sample size (protocol default: 50000).",
    )
    parser.add_argument(
        "--input-sha256",
        type=str,
        default=None,
        help="Precomputed SHA-256 hex digest of --input (optional).",
    )
    parser.add_argument(
        "--inspect-only",
        action="store_true",
        help="Print only key names and value types for the first 3 rows and exit.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.inspect_only:
        schemas = inspect_schema(args.input, rows=3)
        print(json.dumps(schemas, indent=2, sort_keys=True))
        return 0

    if args.output.exists():
        print(
            f"ERROR: Refusing to overwrite existing output: {args.output}",
            file=sys.stderr,
        )
        return 2

    result = evaluate_pairs(
        input_path=args.input,
        max_sample=args.max_sample,
        input_sha256=args.input_sha256,
    )
    _write_result_json(args.output, result)

    summary = {
        "output": str(args.output),
        "protocol_id": result["protocol_id"],
        "tier": result["tier"],
        "selected_total": result["sampling"]["selected_total"],
        "sample_manifest_hash": result["sampling"]["sample_manifest_hash"],
        "metrics": result["metrics"],
        "abstentions_total": result["abstentions"]["total"],
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
