"""Drive the Streamlit app without a browser or an API key."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from billdecoder.config import get_settings
from billdecoder.extract import _cache_key
from billdecoder.normalize import normalize_record

SOURCE = Path(__file__).resolve().parent.parent


@pytest.fixture
def app(tmp_path, monkeypatch):
    """The app with no key, and saved readings for the four hand-labelled training bills."""
    monkeypatch.setenv("CACHE_DIR", str(tmp_path))
    for name in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "API_KEY"):
        monkeypatch.setenv(name, "")
    for fx in (SOURCE / "tests" / "fixtures").glob("*.json"):
        image = next((SOURCE / "data" / "train" / "bills").glob(f"{fx.stem}.*")).read_bytes()
        record = normalize_record(json.loads(fx.read_text(encoding="utf-8")))
        (tmp_path / f"{_cache_key(image, get_settings())}.json").write_text(json.dumps({"record": record}))
    return AppTest.from_file(str(SOURCE / "app.py"), default_timeout=30).run()


def click(at, label):
    next(b for b in at.button if b.label == label).click()
    return at.run()


def test_missing_key_is_explained(app):
    assert not app.exception and "No API key" in app.warning[0].value


def test_cases_answer_and_draft(app):
    at = click(app, "Use the training bills")
    assert not at.exception
    statuses = dict(zip(at.dataframe[0].value["Case"], at.dataframe[0].value["Status"]))
    assert statuses["KESC_0008"].endswith("Ready") and statuses["IESCO_0004"].endswith("Needs review")
    assert statuses["LESCO_0005"].endswith("Couldn't read")  # no saved reading and no key: reported, not a crash
    at = click(at, "Why is it so high?")
    at = click(at, "Get answer")
    at = click(at, "Draft reply")
    assert not at.exception
    assert any("Dear Customer" in t.value for t in at.text_area)
