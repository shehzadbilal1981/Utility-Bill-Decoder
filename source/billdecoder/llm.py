"""Thin wrapper around the Anthropic Messages API: image preparation, tool calls, errors."""
from __future__ import annotations

import base64
import io
import json
import logging
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from .config import ConfigError, Settings

log = logging.getLogger(__name__)

MAX_FULL_SIDE = 2000
MAX_TILE_SIDE = 1800


class BillImageError(ValueError):
    """The bill image could not be opened or is not a usable image."""


class LLMError(RuntimeError):
    """The model call failed (network, auth, rate limit, bad response...)."""


@dataclass
class PreparedImage:
    media_type: str
    data_b64: str

    def as_block(self) -> dict:
        return {"type": "image", "source": {"type": "base64", "media_type": self.media_type, "data": self.data_b64}}


def load_image(source: str | Path | bytes) -> Image.Image:
    """Open an image from a path or raw bytes, fix EXIF rotation and convert to RGB."""
    try:
        img = Image.open(io.BytesIO(source)) if isinstance(source, (bytes, bytearray)) else Image.open(source)
        img.load()
    except FileNotFoundError:
        raise BillImageError(f"Bill image not found: {source}") from None
    except (UnidentifiedImageError, OSError) as exc:
        raise BillImageError("The file is not a readable image (expected .png or .jpg).") from exc
    img = ImageOps.exif_transpose(img).convert("RGB")
    if min(img.size) < 200:
        raise BillImageError(f"Image is too small to read ({img.size[0]}x{img.size[1]} px).")
    return img


def _encode(img: Image.Image, max_side: int) -> PreparedImage:
    img = img.copy()
    img.thumbnail((max_side, max_side), Image.LANCZOS)
    for quality in (92, 85, 75):
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        if buf.tell() < 3_500_000:  # API limit is 5 MB after base64 (x1.33)
            break
    return PreparedImage("image/jpeg", base64.b64encode(buf.getvalue()).decode("ascii"))


def prepare_images(img: Image.Image, use_tiles: bool) -> list[PreparedImage]:
    """Full page, plus (optionally) overlapping top/bottom crops at higher effective resolution."""
    images = [_encode(img, MAX_FULL_SIDE)]
    if use_tiles:
        w, h = img.size
        images.append(_encode(img.crop((0, 0, w, int(h * 0.56))), MAX_TILE_SIDE))
        images.append(_encode(img.crop((0, int(h * 0.44), w, h)), MAX_TILE_SIDE))
    return images


class AnthropicClient:
    def __init__(self, settings: Settings):
        if settings.model_provider != "anthropic":
            raise ConfigError(
                f"MODEL_PROVIDER={settings.model_provider!r} is not supported; only 'anthropic' is implemented."
            )
        try:
            import anthropic
        except ImportError as exc:  # pragma: no cover
            raise ConfigError("The 'anthropic' package is not installed. Run: pip install -r requirements.txt") from exc
        self._anthropic = anthropic
        self.settings = settings
        self.client = anthropic.Anthropic(
            api_key=settings.require_api_key(), timeout=settings.request_timeout, max_retries=3
        )

    def _call(self, **kwargs):
        a = self._anthropic
        try:
            return self.client.messages.create(model=self.settings.model_name, **kwargs)
        except a.AuthenticationError as exc:
            raise LLMError("The API key was rejected (authentication error). Check ANTHROPIC_API_KEY.") from exc
        except a.NotFoundError as exc:
            raise LLMError(f"Model '{self.settings.model_name}' was not found. Check MODEL_NAME.") from exc
        except a.RateLimitError as exc:
            raise LLMError("Rate limit reached at the model provider. Wait a minute and try again.") from exc
        except a.APIConnectionError as exc:
            raise LLMError("Could not reach the model API (network error).") from exc
        except a.APIStatusError as exc:
            if "credit balance is too low" in str(exc).lower():
                raise LLMError("The API account has no credit left. Add credit at "
                               "https://platform.claude.com/buy_credits and run this again.") from exc
            raise LLMError(f"Model API error {exc.status_code}: {getattr(exc, 'message', exc)}") from exc

    def call_tool(self, system: str, content: list[dict], tool: dict, max_tokens: int = 20000) -> dict:
        """Get one structured result through a tool call.

        Current Claude models don't accept a forced tool choice, so the prompt asks for the call and a reply
        without one is asked again. Thinking counts towards max_tokens, hence the generous limit.
        """
        reminder = {"type": "text", "text": f"Return the result only by calling the `{tool['name']}` tool."}
        for attempt in range(2):
            resp = self._call(system=system, messages=[{"role": "user", "content": content + [reminder]}], tools=[tool],
                              tool_choice={"type": "auto"}, max_tokens=max_tokens,
                              output_config={"effort": self.settings.effort})
            if resp.stop_reason == "max_tokens":
                raise LLMError("The model ran out of output tokens before finishing. Try a lower MODEL_EFFORT.")
            for block in resp.content:
                if block.type == "tool_use" and block.name == tool["name"]:
                    return dict(block.input)
            log.warning("No %s call in the model's reply (attempt %d)", tool["name"], attempt + 1)
        raise LLMError("The model did not return a structured result.")

    def complete(self, system: str, user: str, max_tokens: int = 8000) -> str:
        resp = self._call(system=system, messages=[{"role": "user", "content": user}], max_tokens=max_tokens,
                          output_config={"effort": "low"})
        text = "".join(b.text for b in resp.content if b.type == "text").strip()
        if not text or resp.stop_reason == "max_tokens":
            raise LLMError("The model returned an empty or unfinished answer. Try again.")
        return text


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1)
