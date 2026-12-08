"""Runtime configuration, loaded from the project's .env file.

Secrets are read here and never logged, returned by the API, or exported.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env", override=False)


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _bool(name: str, default: bool = False) -> bool:
    v = _env(name)
    return default if not v else v.lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    # Telegram
    telegram_api_id: str = field(default_factory=lambda: _env("TELEGRAM_API_ID"))
    telegram_api_hash: str = field(default_factory=lambda: _env("TELEGRAM_API_HASH"))
    telegram_phone: str = field(default_factory=lambda: _env("TELEGRAM_PHONE"))
    telegram_session_path: str = field(default_factory=lambda: _env("TELEGRAM_SESSION_PATH"))
    session_encryption_key: str = field(default_factory=lambda: _env("SESSION_ENCRYPTION_KEY"))
    # Google
    youtube_api_key: str = field(default_factory=lambda: _env("YOUTUBE_API_KEY"))
    factcheck_api_key: str = field(default_factory=lambda: _env("FACTCHECK_API_KEY"))
    youtube_data_max_age_days: int = field(default_factory=lambda: int(_env("YOUTUBE_DATA_MAX_AGE_DAYS", "30") or 30))
    # NVIDIA build.nvidia.com hosted model for every AI text task (trial terms: prototyping/evaluation only)
    nvidia_api_key: str = field(default_factory=lambda: _env("NVIDIA_API_KEY"))
    nvidia_model: str = field(default_factory=lambda: _env("NVIDIA_MODEL", "nvidia/nemotron-3-ultra-550b-a55b"))
    nvidia_min_interval_s: float = field(default_factory=lambda: float(_env("NVIDIA_MIN_INTERVAL_S", "1.6")))
    # AI calls (and news searches) in flight at once in the claims step; pacing above still applies to all of them
    nvidia_workers: int = field(default_factory=lambda: int(_env("NVIDIA_WORKERS", "4")))
    read_articles: bool = field(default_factory=lambda: _env("READ_ARTICLES", "true").lower() == "true")
    # News corroboration for claims: "gdelt" (free, no key; only search keywords are sent) or "off"
    news_corroboration: str = field(default_factory=lambda: _env("NEWS_CORROBORATION", "rss").lower())
    # Local embedding model (Ollama)
    ollama_url: str = field(default_factory=lambda: _env("OLLAMA_URL", "http://localhost:11434"))
    embedding_model: str = field(default_factory=lambda: _env("LOCAL_EMBEDDING_MODEL", "bge-m3"))
    # App
    timezone: str = field(default_factory=lambda: _env("DEFAULT_TIMEZONE", "Asia/Dubai"))
    api_port: int = field(default_factory=lambda: int(_env("API_PORT", "8000") or 8000))
    data_dir: Path = field(default_factory=lambda: Path(_env("SOCMINT_DATA_DIR") or (ROOT / "data")))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "socmint.db"

    @property
    def ollama_base(self) -> str:
        # The .env originally targeted Docker; when running natively that host does not resolve.
        url = self.ollama_url.rstrip("/")
        if "host.docker.internal" in url and not Path("/.dockerenv").exists():
            url = url.replace("host.docker.internal", "localhost")
        # Windows tries IPv6 ::1 first for "localhost"; Ollama listens on IPv4 only, so every new connection
        # waited ~2 s for the failed IPv6 attempt. Use the IPv4 loopback directly.
        return url.replace("://localhost", "://127.0.0.1")

    @property
    def telegram_configured(self) -> bool:
        return bool(self.telegram_api_id and self.telegram_api_hash)

    @property
    def youtube_configured(self) -> bool:
        return bool(self.youtube_api_key)

    @property
    def factcheck_configured(self) -> bool:
        return bool(self.factcheck_api_key)

    def public_status(self) -> dict:
        """Configuration summary that is safe to show in the UI (no secret values)."""
        return {
            "telegram_configured": self.telegram_configured,
            "telegram_session_present": bool(self.telegram_session_path)
            and (Path(self.telegram_session_path).exists() or Path(self.telegram_session_path + ".enc").exists()),
            "youtube_configured": self.youtube_configured,
            "factcheck_configured": self.factcheck_configured,
            "nvidia_configured": bool(self.nvidia_api_key),
            "nvidia_model": self.nvidia_model,
            "local_embedding_model": self.embedding_model,
            "timezone": self.timezone,
            "youtube_data_max_age_days": self.youtube_data_max_age_days,
        }


settings = Settings()
