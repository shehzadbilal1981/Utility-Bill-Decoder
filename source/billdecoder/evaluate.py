"""Score live extraction against the hand-labelled training fixtures.

    python -m billdecoder.evaluate            # needs an API key; uses data/train/bills
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .config import SOURCE_DIR, ConfigError, get_settings
from .extract import extract_bill
from .llm import BillImageError, LLMError
from .normalize import normalize_record, to_level1
from .pipeline import find_image, provider_hint
from .schema import LEVEL1_FIELDS

FIXTURES = SOURCE_DIR / "tests" / "fixtures"
TRAIN = SOURCE_DIR / "data" / "train" / "bills"


def _eq(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) < 0.011
    return a == b


def compare(expected: dict, got: dict) -> list[str]:
    diffs = []
    exp_l1, got_l1 = to_level1(expected), to_level1(got)
    for f in LEVEL1_FIELDS:
        e, g = exp_l1[f], got_l1[f]
        if f in ("charges", "taxes"):
            es = sorted((i["type"], round(i["amount"], 2)) for i in e)
            gs = sorted((i["type"], round(i["amount"], 2)) for i in g)
            if es != gs:
                diffs.append(f"{f}: expected {es} got {gs}")
        elif not _eq(e, g):
            diffs.append(f"{f}: expected {e!r} got {g!r}")
    eu = {h["month"]: h["units"] for h in expected.get("usage_history") or []}
    gu = {h["month"]: h["units"] for h in got.get("usage_history") or []}
    bad = [m for m in eu if not _eq(eu[m], gu.get(m))]
    if bad:
        diffs.append(f"usage_history wrong/missing for {bad}")
    return diffs


def main() -> int:
    settings = get_settings()
    total_fields = total_ok = 0
    for fx in sorted(FIXTURES.glob("*.json")):
        img = find_image(TRAIN, fx.stem)
        if img is None:
            continue
        expected = normalize_record(json.loads(fx.read_text(encoding="utf-8")))
        got = extract_bill(img, settings, provider_hint=provider_hint(fx.stem)).record
        diffs = compare(expected, got)
        field_diffs = [d for d in diffs if not d.startswith("usage_history")]
        total_fields += len(LEVEL1_FIELDS)
        total_ok += len(LEVEL1_FIELDS) - len(field_diffs)
        print(f"{fx.stem}: {len(LEVEL1_FIELDS) - len(field_diffs)}/{len(LEVEL1_FIELDS)} Level 1 fields correct")
        for d in diffs:
            print("   - " + d)
    if total_fields:
        print(f"\nOverall Level 1 field accuracy: {total_ok}/{total_fields} = {total_ok / total_fields:.1%}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ConfigError, BillImageError, LLMError) as err:
        sys.exit(f"Error: {err}")
