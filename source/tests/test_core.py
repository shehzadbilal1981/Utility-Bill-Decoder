"""Offline tests: normalisation, checks, Level 1 projection and Level 2 calculators.

Fixtures in tests/fixtures are hand-transcribed from the training bills in the shape the model returns,
so the whole pipeline after the model call can be tested without an API key.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from billdecoder.answers import BillView, answer_question, forecast_next, match_intent
from billdecoder.normalize import normalize_record, to_date, to_level1, to_month, to_number
from billdecoder.schema import LEVEL1_FIELDS
from billdecoder.validate import check_record

ROOT = Path(__file__).resolve().parent
FIXTURES = sorted((ROOT / "fixtures").glob("*.json"))
QUESTIONS = [r["question"] for r in csv.DictReader(open(ROOT.parent / "data/test/csv/level2.csv", encoding="utf-8"))][:12]


def load(name: str) -> dict:
    return normalize_record(json.loads((ROOT / "fixtures" / f"{name}.json").read_text(encoding="utf-8")))


@pytest.mark.parametrize("raw,expected", [
    ("Rs. 19,964", 19964), ("38209CR", -38209), ("1,280.14", 1280.14), ("", None), ("-0.41", -0.41), (None, None)])
def test_to_number(raw, expected):
    assert to_number(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("22nd Sep 2026", "2026-09-22"), ("04-Sep-26", "2026-09-04"), ("15 SEP 26", "2026-09-15"),
    ("27/08/26", "2026-08-27"), ("2026-04-21", "2026-04-21"), ("garbage", None)])
def test_to_date(raw, expected):
    assert to_date(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("MAR 2026", "2026-03"), ("Sep-26", "2026-09"), ("03/26", "2026-03"), ("Sep25", "2025-09"), ("JUL 2026", "2026-07")])
def test_to_month(raw, expected):
    assert to_month(raw) == expected


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.stem)
def test_fixture_is_consistent_and_level1_complete(path):
    rec = normalize_record(json.loads(path.read_text(encoding="utf-8")))
    assert check_record(rec) == []
    l1 = to_level1(rec)
    assert list(l1) == LEVEL1_FIELDS
    assert all(set(c) == {"type", "amount"} for c in l1["charges"] + l1["taxes"])
    json.dumps(l1)  # serialisable


def test_ke_level1_matches_guide_example():
    l1 = to_level1(load("KESC_0008"))
    assert l1["provider"] == "KE" and l1["tariff"] == "A1-R" and l1["sanctioned_load_kw"] == 3
    assert l1["bill_month"] == "2026-04" and l1["due_date"] == "2026-04-21"
    assert l1["total_taxes"] == 569.62 and l1["current_bill"] == 3430.24
    assert l1["arrears"] == -0.53 and l1["payable_after_due_date"] == 3716


def test_digital_layout_rules():
    rec = load("IESCO_0004")
    types = [(c["type"], c["amount"]) for c in rec["charges"]]
    assert ("subsidy", -3332) in types            # subsidy made negative
    assert all(c["label"] != "Net Electricity Charges" for c in rec["charges"])  # subtotal dropped
    assert rec["taxes"] == [] and rec["total_taxes"] == 498
    assert rec["payable_after_due_date"] == 3812  # highest late amount


def test_all_standard_questions_route_to_calculators():
    assert len(QUESTIONS) == 12
    names = [match_intent(q)[0] for q in QUESTIONS]
    assert len(set(names)) == 12, names


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.stem)
def test_every_question_answers(path):
    rec = normalize_record(json.loads(path.read_text(encoding="utf-8")))
    for q in QUESTIONS:
        ans, method = answer_question(rec, q)
        assert method.startswith("calculator:") and len(ans) > 30


def test_guide_sample_numbers():
    v = BillView(load("KESC_0008"))
    over_200 = [m for m, u in v.prev12() if u > 200]
    assert over_200 == ["2025-07", "2025-08"]   # guide: July 2025 (239) and August 2025 (203)
    ans, _ = answer_question(v.r, "Am I consuming more units than in the same month last year?")
    assert "151 units" in ans and "141 units" in ans and "10 units more" in ans


def test_payments_flags_unpaid_month():
    ans, _ = answer_question(load("IESCO_0004"), QUESTIONS[7])
    assert "July 2026" in ans and "not every bill" in ans


def test_forecast_is_labelled():
    est, how = forecast_next(BillView(load("KESC_0008")))
    assert round(est) == 148 and "scaled" in how
    ans, _ = answer_question(load("KESC_0008"), QUESTIONS[9])
    assert ans.startswith("Estimate")


def test_net_metering_detected():
    assert "net-metered (solar) connection." in answer_question(load("KESC_0004"), QUESTIONS[0])[0]
    assert "standard connection" in answer_question(load("KESC_0008"), QUESTIONS[0])[0]


def test_batch_pipeline_writes_valid_csvs(tmp_path, monkeypatch):
    """End-to-end batch run with a stub model (returns the KESC_0008 fixture for every bill)."""
    from dataclasses import replace

    import billdecoder.pipeline as pipeline
    from billdecoder.config import get_settings

    raw = json.loads((ROOT / "fixtures" / "KESC_0008.json").read_text(encoding="utf-8"))

    class StubClient:
        def __init__(self, settings):
            pass

        def call_tool(self, *a, **k):
            return dict(raw)

        def complete(self, *a, **k):
            return "stub answer"

    monkeypatch.setattr(pipeline, "AnthropicClient", StubClient)
    settings = replace(get_settings(), use_cache=False)
    summary = pipeline.run_batch(ROOT.parent / "data/test/bills", tmp_path, settings=settings, workers=2)
    assert summary["failed"] == []
    l1 = list(csv.DictReader(open(tmp_path / "level1.csv", encoding="utf-8")))
    l2 = list(csv.DictReader(open(tmp_path / "level2.csv", encoding="utf-8")))
    assert len(l1) == 10 and len(l2) == 120
    tpl = list(csv.DictReader(open(ROOT.parent / "data/test/csv/level2.csv", encoding="utf-8")))
    assert [(r["bill_id"], r["question_id"], r["question"]) for r in l2] == \
           [(r["bill_id"], r["question_id"], r["question"]) for r in tpl]
    for row in l1:
        assert list(json.loads(row["json"])) == LEVEL1_FIELDS
    assert all(r["answer"].strip() for r in l2)
