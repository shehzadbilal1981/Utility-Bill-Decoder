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


# provider -> (default model, environment variables that may hold its key, name shown to people)
PROVIDERS = {
    "gemini": ("gemini-4-hydrogen", ("GEMINI_API_KEY", "GOOGLE_API_KEY", "API_KEY"), "Google Gemini"),
    "anthropic": ("claude-opus-5-6", ("ANTHROPIC_API_KEY", "API_KEY"), "Anthropic"),
}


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

    def check_provider(self) -> None:
        if self.model_provider not in PROVIDERS:
            raise ConfigError(f"MODEL_PROVIDER={self.model_provider!r} is not supported. Use one of: {', '.join(PROVIDERS)}.")
        prefix = {"gemini": "claude", "anthropic": "gemini"}[self.model_provider]
        if self.model_name.lower().startswith(prefix):
            raise ConfigError(f"MODEL_NAME={self.model_name} doesn't belong to MODEL_PROVIDER={self.model_provider}. "
                              f"For this provider, try MODEL_NAME={PROVIDERS[self.model_provider][0]}.")

    @property
    def has_api_key(self) -> bool:
        return bool(self.api_key and not self.api_key.startswith("your-"))

    def require_api_key(self) -> str:
        self.check_provider()
        if not self.has_api_key:
            _, names, label = PROVIDERS[self.model_provider]
            raise ConfigError(f"No API key found. Copy source/.env.example to source/.env and set {names[0]} "
                              f"to your {label} API key.")
        return self.api_key


def _api_key(provider: str) -> str | None:
    """First real key among the provider's variables; an unedited placeholder doesn't hide a real one."""
    values = [(os.getenv(n) or "").strip() for n in PROVIDERS.get(provider, ("", (), ""))[1]]
    return next((v for v in values if v and not v.startswith("your-")), None)


def get_settings() -> Settings:
    provider = (os.getenv("MODEL_PROVIDER") or "gemini").strip().lower()
    cache_dir = Path(os.getenv("CACHE_DIR") or ".cache")
    if not cache_dir.is_absolute():
        cache_dir = SOURCE_DIR / cache_dir
    return Settings(
        model_provider=provider,
        model_name=(os.getenv("MODEL_NAME") or PROVIDERS.get(provider, ("",))[0]).strip(),
        api_key=_api_key(provider),
        use_tiles=_bool("EXTRACT_USE_TILES", True),
        max_repair_passes=int(os.getenv("EXTRACT_REPAIR_PASSES", "1")),
        cache_dir=cache_dir,
        use_cache=_bool("USE_CACHE", True),
        request_timeout=float(os.getenv("REQUEST_TIMEOUT", "300")),
        effort=(os.getenv("MODEL_EFFORT") or "high").strip().lower(),
    )
