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

    monkeypatch.setattr(pipeline, "make_client", StubClient)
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


# ----------------------------------------------------------------------------- Challenge 002
from billdecoder.checks import CANT_CHECK, MATCH, MISMATCH, NEEDS_REVIEW, READY, case_status, run_checks  # noqa: E402
from billdecoder.llm import LLMError  # noqa: E402
from billdecoder.reply import draft_reply  # noqa: E402


def results(rec):
    checks = run_checks(to_level1(rec), rec)
    return {c.name: c for c in checks}, case_status(to_level1(rec), checks)


def test_checks_all_match_is_ready():
    c, (status, reasons) = results(load("KESC_0008"))
    assert [x.result for x in c.values()] == [MATCH] * 4 and status == READY and reasons == []


def test_checks_combined_tax_cant_be_checked():
    c, (status, _) = results(load("LESCO_0006"))
    assert c["Taxes"].result == CANT_CHECK and "combined" in c["Taxes"].note and status == READY


def test_checks_fpa_outside_subtotal_needs_review_with_reason():
    c, (status, _) = results(load("IESCO_0004"))
    assert c["Charges"].result == MISMATCH and "fuel adjustment" in c["Charges"].note
    assert c["Current bill"].result == MATCH  # 3,268 vs 3,267: exactly PKR 1 is still a match
    assert status == NEEDS_REVIEW


def test_checks_several_meter_rows_cant_be_checked():
    c, (status, _) = results(load("KESC_0004"))
    assert c["Units"].result == CANT_CHECK and "several reading rows" in c["Units"].note and status == READY


def test_checks_apply_multiplying_factor_and_leave_values_alone():
    rec = load("KESC_0008")
    rec.update(multiplying_factor=40, units_consumed=6040)
    before = json.dumps(to_level1(rec))
    assert results(rec)[0]["Units"].result == MATCH
    rec["multiplying_factor"] = None
    assert results(rec)[0]["Units"].result == MISMATCH
    assert json.dumps(to_level1(rec)) == before


@pytest.mark.parametrize("field", ["due_date", "payable_within_due_date"])
def test_missing_due_date_or_amount_needs_review(field):
    rec = load("KESC_0008")
    rec[field] = None
    assert results(rec)[1][0] == NEEDS_REVIEW


@pytest.mark.parametrize("question,expected", [
    ("What am I paying before taxes?", ["2,860.62", "83.4%", "3,430.24", "569.62"]),
    ("How does my usage this month compare with July 2025?", ["151", "239", "88 units", "36.8%"]),
    ("Roughly what does each unit cost me?", ["22.72", "18.94", "estimate"]),
])
def test_guide_sample_questions(question, expected):
    ans, method = answer_question(load("KESC_0008"), question)
    assert method.startswith("calculator:")
    assert all(e in ans for e in expected), ans


@pytest.mark.parametrize("question", [
    "What is the Additional Surcharge (PHL)?", "Can I pay next month instead?", "When is my due date?",
    "How much did I pay compared to March?"])
def test_other_questions_go_to_the_model(question):
    assert match_intent(question) is None


def test_payments_older_than_the_bill_are_not_matched_to_it():
    ans, _ = answer_question(load("KESC_0004"), QUESTIONS[7])
    assert "part-payment" not in ans and "no payment made against those bills" in ans


class FakeClient:
    def __init__(self, text=None):
        self.text = text

    def complete(self, *a, **k):
        if self.text is None:
            raise LLMError("offline")
        return self.text


def test_draft_reply_rejects_invented_figures_and_survives_errors():
    answer = "You pay PKR 3,430 by 21 April 2026."
    assert draft_reply("q", answer, FakeClient("Dear Customer, please pay PKR 3,430."))[0].endswith("3,430.")
    for client in (FakeClient("Please pay PKR 3,500."), FakeClient(None), None):
        text, _ = draft_reply("q", answer, client)
        assert answer in text and text.startswith("Dear Customer")


def test_extraction_request_suits_current_models(monkeypatch):
    """No forced tool choice or sampling settings; a reply without the tool call is asked again."""
    from dataclasses import replace
    from types import SimpleNamespace as NS

    from billdecoder.config import get_settings
    from billdecoder.llm import AnthropicClient

    replies = [NS(stop_reason="end_turn", content=[NS(type="text", text="Here you go")]),
               NS(stop_reason="tool_use", content=[NS(type="thinking", thinking=""),
                                                   NS(type="tool_use", name="record_bill", input={"provider": "KE"})])]
    sent = []
    client = AnthropicClient(replace(get_settings(), api_key="test"))
    monkeypatch.setattr(client.client.messages, "create", lambda **k: (sent.append(k), replies.pop(0))[1])
    assert client.call_tool("s", [{"type": "text", "text": "x"}], {"name": "record_bill"}) == {"provider": "KE"}
    assert len(sent) == 2 and all(k["tool_choice"] == {"type": "auto"} and "temperature" not in k for k in sent)


def test_no_credit_is_explained(monkeypatch):
    from dataclasses import replace

    import anthropic

    from billdecoder.config import get_settings
    from billdecoder.llm import AnthropicClient

    client = AnthropicClient(replace(get_settings(), api_key="test"))
    error = anthropic.BadRequestError.__new__(anthropic.BadRequestError)
    Exception.__init__(error, "400 Your credit balance is too low")

    def fail(**_):
        raise error

    monkeypatch.setattr(client.client.messages, "create", fail)
    with pytest.raises(LLMError, match="no credit left"):
        client.complete("s", "u")


@pytest.mark.parametrize("printed,due,expected", [
    ("Till 15-OCT-26", "2026-10-12", "until 15 October 2026"),
    ("Upto 04/05/26", "2026-04-29", "until 4 May 2026"),
    ("from 23-Sep-26 - 25-Sep-26", "2026-09-22", "from 23 September 2026 to 25 September 2026"),
    ("from 21-Apr - 23-Apr", "2026-04-20", "from 21 April 2026 to 23 April 2026"),
    ("After 01--CT", "2026-09-28", "after 1 October 2026 (printed as 'After 01--CT')"),
    ("after 02-Jan", "2026-12-28", "after 2 January 2027"),
    ("second stage", None, "second stage"), (None, None, "after the due date")])
def test_late_payment_windows_read_naturally(printed, due, expected):
    from billdecoder.answers import _window_text
    assert _window_text(printed, due) == expected


def test_uneven_history_uses_recent_months_and_zero_fpa_units_are_explained():
    rec = {"bill_month": "2026-09", "units_consumed": 417, "charges": [], "fpa": {"amount": 806, "reference_month": "2026-07", "units": 0},
           "usage_history": [{"month": m, "units": u} for m, u in
                             (("2025-09", 30), ("2025-10", 829), ("2026-07", 327), ("2026-08", 426))]}
    rec = normalize_record(rec)
    assert "about 390 units for October 2026" in answer_question(rec, QUESTIONS[9])[0]
    fpa = answer_question(rec, QUESTIONS[2])[0]
    assert "prints 0 units" in fpa and "327 units" in fpa
