"""Bill image -> rich record (model reads, code normalises and checks, model re-reads on failures)."""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from .config import PROMPT_VERSION, Settings, get_settings
from .llm import AnthropicClient, dumps, load_image, prepare_images
from .normalize import normalize_record, to_level1
from .prompts import EXTRACTION_SYSTEM, EXTRACTION_USER_SINGLE, EXTRACTION_USER_TILED, REPAIR_USER
from .schema import EXTRACTION_TOOL
from .validate import check_record

log = logging.getLogger(__name__)


@dataclass
class Extraction:
    record: dict
    level1: dict
    problems: list[str] = field(default_factory=list)
    passes: int = 1
    from_cache: bool = False


def _cache_key(image_bytes: bytes, settings: Settings) -> str:
    h = hashlib.sha256(image_bytes)
    h.update(f"{settings.model_name}|{settings.effort}|{PROMPT_VERSION}|tiles={settings.use_tiles}".encode())
    return h.hexdigest()[:32]


def _read_bytes(source: str | Path | bytes) -> bytes:
    if isinstance(source, (bytes, bytearray)):
        return bytes(source)
    return Path(source).read_bytes()


def extract_bill(source: str | Path | bytes, settings: Settings | None = None,
                 client: AnthropicClient | None = None, provider_hint: str | None = None) -> Extraction:
    """Extract one bill. `source` is a file path or raw image bytes."""
    settings = settings or get_settings()
    img = load_image(source)  # raises BillImageError early, before any API call
    image_bytes = _read_bytes(source)

    cache_file = settings.cache_dir / f"{_cache_key(image_bytes, settings)}.json"
    if settings.use_cache and cache_file.exists():
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        record = cached["record"]
        return Extraction(record, to_level1(record), cached.get("problems", []), cached.get("passes", 1), True)

    client = client or AnthropicClient(settings)
    images = prepare_images(img, settings.use_tiles)
    intro = EXTRACTION_USER_TILED if settings.use_tiles else EXTRACTION_USER_SINGLE
    if provider_hint:
        intro += f" (The file name suggests the provider is {provider_hint}; trust what is printed on the bill.)"
    content = [b.as_block() for b in images] + [{"type": "text", "text": intro}]

    raw = client.call_tool(EXTRACTION_SYSTEM, content, EXTRACTION_TOOL)
    record = normalize_record(raw)
    problems = check_record(record)
    passes = 1

    while problems and passes <= settings.max_repair_passes:
        log.info("Re-reading bill: %s", problems)
        repair_text = REPAIR_USER.format(problems="\n".join(f"- {p}" for p in problems), previous=dumps(raw))
        raw2 = client.call_tool(EXTRACTION_SYSTEM, [b.as_block() for b in images] + [{"type": "text", "text": repair_text}],
                                EXTRACTION_TOOL)
        record2 = normalize_record(raw2)
        problems2 = check_record(record2)
        passes += 1
        if len(problems2) <= len(problems):
            raw, record, problems = raw2, record2, problems2
        else:
            break

    if settings.use_cache:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps({"record": record, "problems": problems, "passes": passes,
                                          "model": settings.model_name, "prompt_version": PROMPT_VERSION},
                                         ensure_ascii=False, indent=1), encoding="utf-8")
    return Extraction(record, to_level1(record), problems, passes, False)
