"""Runtime configuration, read from environment variables (and an optional .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:  # python-dotenv is optional at import time so unit tests run without it
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    load_dotenv()  # also honour a .env in the current working directory
except ImportError:  # pragma: no cover
    pass

SOURCE_DIR = Path(__file__).resolve().parent.parent

# Bump when prompts or the extraction schema change, so cached results are not reused.
PROMPT_VERSION = "v4"


class ConfigError(RuntimeError):
    """Raised when required configuration (such as the API key) is missing."""


def _bool(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None or val.strip() == "":
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    model_provider: str
    model_name: str
    api_key: str | None
    use_tiles: bool
    max_repair_passes: int
    cache_dir: Path
    use_cache: bool
    request_timeout: float
    effort: str

    def require_api_key(self) -> str:
        if not self.api_key or self.api_key.startswith("your-"):
            raise ConfigError(
                "No API key found. Copy source/.env.example to source/.env and set "
                "ANTHROPIC_API_KEY (or API_KEY) to your Anthropic API key."
            )
        return self.api_key


def get_settings() -> Settings:
    cache_dir = Path(os.getenv("CACHE_DIR") or ".cache")
    if not cache_dir.is_absolute():
        cache_dir = SOURCE_DIR / cache_dir
    return Settings(
        model_provider=os.getenv("MODEL_PROVIDER", "anthropic").strip().lower(),
        model_name=os.getenv("MODEL_NAME", "claude-opus-5-6").strip(),
        api_key=(os.getenv("ANTHROPIC_API_KEY") or os.getenv("API_KEY") or "").strip() or None,
        use_tiles=_bool("EXTRACT_USE_TILES", True),
        max_repair_passes=int(os.getenv("EXTRACT_REPAIR_PASSES", "1")),
        cache_dir=cache_dir,
        use_cache=_bool("USE_CACHE", True),
        request_timeout=float(os.getenv("REQUEST_TIMEOUT", "300")),
        effort=(os.getenv("MODEL_EFFORT") or "high").strip().lower(),
    )
