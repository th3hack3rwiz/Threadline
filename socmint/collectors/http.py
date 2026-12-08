"""HTTP helper with response caching, retry/back-off and secret-free cache keys."""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from ..db import connect, utcnow

SECRET_PARAMS = {"key", "api_key", "access_token"}


class QuotaExceeded(RuntimeError):
    pass


class ApiError(RuntimeError):
    def __init__(self, status: int, reason: str, message: str):
        super().__init__(f"HTTP {status} {reason}: {message}")
        self.status, self.reason = status, reason


def _cache_key(url: str, params: dict[str, Any]) -> str:
    safe = {k: v for k, v in sorted(params.items()) if k not in SECRET_PARAMS}
    return hashlib.sha256(f"{url}?{json.dumps(safe, sort_keys=True, default=str)}".encode()).hexdigest()


class CachedClient:
    """GET JSON with an SQLite-backed cache. Retries 429/5xx with exponential back-off."""

    def __init__(self, ttl_hours: float = 6, max_retries: int = 4, timeout: float = 30, conn=None):
        # Pass the collector's own connection: a second connection would block on the collector's
        # uncommitted writes ("database is locked").
        self.shared_conn = conn
        self.ttl = timedelta(hours=ttl_hours)
        self.max_retries = max_retries
        self.client = httpx.Client(timeout=timeout, headers={"User-Agent": "socmint-platform/1.0"})
        self.cache_hits = 0
        self.network_calls = 0

    def close(self) -> None:
        self.client.close()

    def get_json(self, url: str, params: dict[str, Any], use_cache: bool = True) -> tuple[dict, bool]:
        """Returns (payload, from_cache)."""
        key = _cache_key(url, params)
        conn = self.shared_conn or connect()
        try:
            if use_cache:
                row = conn.execute("SELECT response, fetched_at FROM api_cache WHERE key=?", (key,)).fetchone()
                if row:
                    fetched = datetime.fromisoformat(row["fetched_at"].replace("Z", "+00:00"))
                    if datetime.now(timezone.utc) - fetched < self.ttl:
                        self.cache_hits += 1
                        return json.loads(row["response"]), True
            delay = 1.0
            for attempt in range(self.max_retries + 1):
                self.network_calls += 1
                try:
                    r = self.client.get(url, params=params)
                except httpx.TransportError as e:
                    if attempt == self.max_retries:
                        raise ApiError(0, "network", str(e)) from e
                    time.sleep(delay)
                    delay *= 2
                    continue
                if r.status_code == 200:
                    data = r.json()
                    conn.execute("INSERT OR REPLACE INTO api_cache(key, response, fetched_at) VALUES (?,?,?)",
                                 (key, json.dumps(data), utcnow()))
                    conn.commit()
                    return data, False
                reason, message = _google_error(r)
                if reason in {"quotaExceeded", "dailyLimitExceeded"}:
                    raise QuotaExceeded(message)
                if (r.status_code == 429 or r.status_code >= 500 or reason == "rateLimitExceeded") and attempt < self.max_retries:
                    retry_after = r.headers.get("Retry-After")
                    time.sleep(float(retry_after) if retry_after and retry_after.isdigit() else delay)
                    delay *= 2
                    continue
                raise ApiError(r.status_code, reason, message)
            raise ApiError(0, "retries", "exhausted retries")
        finally:
            if conn is not self.shared_conn:
                conn.close()

    def get_bytes(self, url: str) -> bytes | None:
        try:
            r = self.client.get(url, follow_redirects=True)
            return r.content if r.status_code == 200 else None
        except httpx.HTTPError:
            return None


def _google_error(r: httpx.Response) -> tuple[str, str]:
    try:
        err = r.json().get("error", {})
        errs = err.get("errors") or [{}]
        reason = errs[0].get("reason") or err.get("status") or str(r.status_code)
        msg = err.get("message", "")
    except ValueError:
        reason, msg = str(r.status_code), r.text[:200]
    # Never echo the API key back into logs.
    return reason, msg.split("key=")[0][:300]


def purge_old_cache(max_age_days: int) -> int:
    conn = connect()
    try:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age_days)).isoformat().replace("+00:00", "Z")
        n = conn.execute("DELETE FROM api_cache WHERE fetched_at < ?", (cutoff,)).rowcount
        conn.commit()
        return n
    finally:
        conn.close()
