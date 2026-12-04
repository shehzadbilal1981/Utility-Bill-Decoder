"""Batch processing: a folder of bills (+ CSV templates) -> output/level1.csv and output/level2.csv."""
from __future__ import annotations

import csv
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from .answers import answer_question
from .config import SOURCE_DIR, Settings, get_settings
from .extract import Extraction, extract_bill
from .llm import AnthropicClient
from .schema import LEVEL1_FIELDS

log = logging.getLogger(__name__)

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
DEFAULT_TEMPLATES = SOURCE_DIR / "data" / "test" / "csv"


def find_image(bills_dir: Path, bill_id: str) -> Path | None:
    for ext in IMAGE_EXTS:
        for candidate in (bills_dir / f"{bill_id}{ext}", bills_dir / f"{bill_id}{ext.upper()}"):
            if candidate.exists():
                return candidate
    return None


def provider_hint(bill_id: str) -> str | None:
    prefix = bill_id.split("_")[0].upper()
    return {"KESC": "KE", "KE": "KE", "LESCO": "LESCO", "IESCO": "IESCO"}.get(prefix)


def _read_csv(path: Path) -> tuple[list[str], list[dict]]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = [r for r in reader if any((v or "").strip() for v in r.values())]
        return list(reader.fieldnames or []), rows


def _write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, quoting=csv.QUOTE_MINIMAL)
        w.writeheader()
        w.writerows(rows)


def empty_level1() -> dict:
    return {f: ([] if f in ("charges", "taxes") else None) for f in LEVEL1_FIELDS}


def run_batch(bills_dir: Path, out_dir: Path, level1_template: Path | None = None,
              level2_template: Path | None = None, records_dir: Path | None = None,
              settings: Settings | None = None, workers: int = 3,
              progress: Callable[[str], None] | None = None) -> dict:
    """Extract every bill, answer every question, write both CSVs. Returns a summary dict."""
    settings = settings or get_settings()
    say = progress or (lambda msg: log.info(msg))
    bills_dir, out_dir = Path(bills_dir), Path(out_dir)
    if not bills_dir.is_dir():
        raise FileNotFoundError(f"Bills folder not found: {bills_dir}")

    level1_template = level1_template or (DEFAULT_TEMPLATES / "level1.csv")
    level2_template = level2_template or (DEFAULT_TEMPLATES / "level2.csv")
    l1_fields, l1_rows = _read_csv(level1_template) if level1_template.exists() else (["bill_id", "json"], [])
    l2_fields, l2_rows = _read_csv(level2_template) if level2_template.exists() else (
        ["bill_id", "question_id", "question", "answer"], [])

    # A folder of bills without matching template rows: build the rows ourselves.
    image_ids = sorted(p.stem for p in bills_dir.iterdir() if p.suffix.lower() in IMAGE_EXTS)
    template_ids = [r["bill_id"] for r in l1_rows]
    if not template_ids or not set(template_ids) & set(image_ids):
        standard_qs = []
        for r in l2_rows:
            if (r["question_id"], r["question"]) not in standard_qs:
                standard_qs.append((r["question_id"], r["question"]))
        standard_qs = list(dict(standard_qs).items())
        l1_rows = [{"bill_id": b, "json": ""} for b in image_ids]
        l2_rows = [{"bill_id": b, "question_id": q, "question": text, "answer": ""}
                   for b in image_ids for q, text in standard_qs]
    bill_ids = [r["bill_id"] for r in l1_rows]

    client = AnthropicClient(settings)  # fails fast on a missing key / unsupported provider
    results: dict[str, Extraction | Exception] = {}

    def work(bill_id: str):
        path = find_image(bills_dir, bill_id)
        if path is None:
            return bill_id, FileNotFoundError(f"No image found for {bill_id} in {bills_dir}")
        try:
            return bill_id, extract_bill(path, settings, client, provider_hint(bill_id))
        except Exception as exc:  # keep going; one bad bill must not stop the batch
            return bill_id, exc

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for bill_id, res in pool.map(work, bill_ids):
            results[bill_id] = res
            if isinstance(res, Exception):
                say(f"{bill_id}: FAILED - {res}")
            else:
                tag = "cache" if res.from_cache else f"{res.passes} pass(es)"
                warn = f", {len(res.problems)} check warning(s)" if res.problems else ""
                say(f"{bill_id}: extracted ({tag}{warn})")

    if records_dir:
        records_dir.mkdir(parents=True, exist_ok=True)
        for bill_id, res in results.items():
            if not isinstance(res, Exception):
                (records_dir / f"{bill_id}.json").write_text(
                    json.dumps({"record": res.record, "check_warnings": res.problems}, ensure_ascii=False, indent=1),
                    encoding="utf-8")

    for row in l1_rows:
        res = results.get(row["bill_id"])
        data = res.level1 if isinstance(res, Extraction) else empty_level1()
        row["json"] = json.dumps(data, ensure_ascii=False, separators=(",", ":"))

    methods: dict[str, int] = {}
    for row in l2_rows:
        res = results.get(row["bill_id"])
        if not isinstance(res, Extraction):
            row["answer"] = f"Sorry, this bill could not be read, so the question can't be answered ({res})."
            continue
        try:
            answer, method = answer_question(res.record, row["question"], client)
        except Exception as exc:
            answer, method = f"Sorry, an error occurred while answering this question ({exc}).", "error"
        row["answer"] = answer
        methods[method.split(":")[0]] = methods.get(method.split(":")[0], 0) + 1

    _write_csv(out_dir / "level1.csv", l1_fields or ["bill_id", "json"], l1_rows)
    _write_csv(out_dir / "level2.csv", l2_fields or ["bill_id", "question_id", "question", "answer"], l2_rows)
    failed = [b for b, r in results.items() if isinstance(r, Exception)]
    summary = {"bills": len(bill_ids), "failed": failed, "answers": len(l2_rows), "answer_methods": methods,
               "level1_csv": str(out_dir / "level1.csv"), "level2_csv": str(out_dir / "level2.csv")}
    say(f"Done: {summary}")
    return summary
