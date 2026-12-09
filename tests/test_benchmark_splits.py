"""Regression tests for the committed Quora split and its leak guard."""

import importlib.util
import json
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "quora_splits", Path(__file__).resolve().parents[1] / "bench" / "quora_splits.py"
)
splits = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(splits)


def test_committed_quora_splits_are_disjoint():
    ledger = json.loads(splits.LOCK.read_text(encoding="utf-8"))
    calibration, test = ledger["calibration"], ledger["test"]
    assert len({row[0] for row in calibration}) == len(calibration) == 512
    assert len({row[0] for row in test}) == len(test) == 1_000
    assert all(len(row[1]) == 64 for row in calibration + test)
    splits.guard(calibration, test)


@pytest.mark.parametrize(
    ("row", "label"),
    [
        ({"id": 5, "text": "Other question"}, "query ID"),
        ({"id": 9, "text": "HALF_WIDTH? café"}, "normalized query text"),
    ],
)
def test_guard_rejects_leaked_id_or_text(row, label):
    test = splits.ledger([{"id": 5, "text": "Ｈａｌｆ width — Cafe\u0301"}])
    with pytest.raises(ValueError, match=label):
        splits.guard(splits.ledger([row]), test)
