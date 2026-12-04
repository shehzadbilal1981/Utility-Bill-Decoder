"""Command line entry point.

    python -m billdecoder run  --bills data/test/bills --out ../output
    python -m billdecoder extract data/train/bills/KESC_0008.png
    python -m billdecoder ask data/train/bills/KESC_0008.png "How much of my bill is taxes?"
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from .answers import answer_question
from .config import SOURCE_DIR, ConfigError, get_settings
from .extract import extract_bill
from .llm import AnthropicClient, BillImageError, LLMError
from .pipeline import run_batch


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="billdecoder", description="Utility Bill Decoder")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="Process a folder of bills and write level1.csv + level2.csv")
    r.add_argument("--bills", type=Path, default=SOURCE_DIR / "data" / "test" / "bills")
    r.add_argument("--level1-template", type=Path, default=None)
    r.add_argument("--level2-template", type=Path, default=None)
    r.add_argument("--out", type=Path, default=SOURCE_DIR.parent / "output")
    r.add_argument("--records", type=Path, default=SOURCE_DIR / "runs", help="Where to save full extracted records")
    r.add_argument("--workers", type=int, default=3)
    r.add_argument("--no-cache", action="store_true", help="Ignore cached extractions")

    e = sub.add_parser("extract", help="Extract one bill and print the Level 1 JSON")
    e.add_argument("image", type=Path)
    e.add_argument("--full", action="store_true", help="Print the full record (history, FPA, notes...)")

    a = sub.add_parser("ask", help="Ask a question about one bill")
    a.add_argument("image", type=Path)
    a.add_argument("question")

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = get_settings()
    try:
        if args.cmd == "run":
            if args.no_cache:
                from dataclasses import replace
                settings = replace(settings, use_cache=False)
            summary = run_batch(args.bills, args.out, args.level1_template, args.level2_template,
                                records_dir=args.records, settings=settings, workers=args.workers, progress=print)
            return 1 if summary["failed"] else 0
        if args.cmd == "extract":
            res = extract_bill(args.image, settings)
            print(json.dumps(res.record if args.full else res.level1, ensure_ascii=False, indent=2))
            if res.problems:
                print("Check warnings:\n- " + "\n- ".join(res.problems), file=sys.stderr)
            return 0
        if args.cmd == "ask":
            client = AnthropicClient(settings)
            res = extract_bill(args.image, settings, client)
            answer, method = answer_question(res.record, args.question, client)
            print(f"{answer}\n\n[{method}]")
            return 0
    except (ConfigError, BillImageError, LLMError, FileNotFoundError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
