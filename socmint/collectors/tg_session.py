"""Telegram session handling.

The collector session grants full access to the dedicated Telegram account, so it is kept
outside the project folder and can be encrypted at rest (Fernet, key derived from
SESSION_ENCRYPTION_KEY). `socmint telegram-secure-session` converts the plain SQLite session
into `<path>.enc`; once that exists it is preferred.
"""
from __future__ import annotations

import base64
import hashlib
from pathlib import Path

from cryptography.fernet import Fernet
from telethon import TelegramClient
from telethon.sessions import SQLiteSession, StringSession

from ..config import settings


def _fernet() -> Fernet:
    if not settings.session_encryption_key:
        raise RuntimeError("SESSION_ENCRYPTION_KEY is empty")
    key = base64.urlsafe_b64encode(hashlib.sha256(settings.session_encryption_key.encode()).digest())
    return Fernet(key)


def session_paths() -> tuple[Path, Path]:
    p = Path(settings.telegram_session_path)
    return p, Path(str(p) + ".enc")


def make_client() -> TelegramClient:
    """Return an (unconnected) client using the encrypted session if present, else the plain one."""
    if not settings.telegram_configured:
        raise RuntimeError("TELEGRAM_API_ID / TELEGRAM_API_HASH are not set in .env")
    plain, enc = session_paths()
    if enc.exists():
        session = StringSession(_fernet().decrypt(enc.read_bytes()).decode())
    else:
        plain.parent.mkdir(parents=True, exist_ok=True)
        # Telethon appends '.session' itself.
        session = str(plain)[: -len(".session")] if str(plain).endswith(".session") else str(plain)
    return TelegramClient(session, int(settings.telegram_api_id), settings.telegram_api_hash,
                          device_model="SOCMINT Collector", system_version="Windows", app_version="1.0",
                          flood_sleep_threshold=60, request_retries=5)


def encrypt_existing_session(delete_plain: bool) -> Path:
    plain, enc = session_paths()
    if not plain.exists():
        raise FileNotFoundError(f"No plain session at {plain}")
    sq = SQLiteSession(str(plain)[: -len(".session")])
    string = StringSession.save(sq)
    sq.close()
    if not string:
        raise RuntimeError("Session is empty (not logged in?)")
    enc.write_bytes(_fernet().encrypt(string.encode()))
    if delete_plain:
        plain.unlink()
    return enc
