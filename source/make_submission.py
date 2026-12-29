"""Check the submission against the guide and build the ZIP:  python make_submission.py"""
from __future__ import annotations

import csv
import json
import subprocess
import sys
import zipfile
from pathlib import Path

from billdecoder.schema import LEVEL1_FIELDS

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "source" / "data" / "test" / "csv"
NAME = "bill-helpdesk-assistant"


def rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def problems() -> list[str]:
    out = []
    for name, keys, value in (("level1.csv", ["bill_id"], "json"), ("level2.csv", ["bill_id", "question_id", "question"], "answer")):
        path = ROOT / "output" / name
        if not path.exists():
            out.append(f"output/{name} is missing. Generate the results first.")
            continue
        got, want = rows(path), rows(TEMPLATES / name)
        if [[r.get(k) for k in keys] for r in got] != [[r[k] for k in keys] for r in want]:
            out.append(f"output/{name}: rows differ from the template.")
        for r in got:
            text = (r.get(value) or "").strip()
            if not text or text.startswith("Sorry,"):
                out.append(f"output/{name}: {r['bill_id']} {r.get('question_id', '')} has no real answer.")
            elif value == "json":
                data = json.loads(text)
                if list(data) != LEVEL1_FIELDS or data["provider"] is None:
                    out.append(f"output/{name}: {r['bill_id']} was not read properly.")
    return out


def main() -> int:
    found = problems()
    if found:
        print("Not ready:\n- " + "\n- ".join(found))
        return 1
    # Only files git tracks or would track, so .env, caches and virtual environments stay out.
    listed = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True, check=True)
    target = ROOT / f"{NAME}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in sorted(set(listed.stdout.splitlines())):
            path = ROOT / rel
            if path.is_file() and path != target and path.name not in (".env", ".gitkeep"):
                z.write(path, f"{NAME}/{rel}")
    size = target.stat().st_size / 1e6
    print(f"Ready: {target} ({size:.1f} MB)")
    if size > 50:
        print("The portal's limit is 50 MB. Link the demo video in the README instead.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
