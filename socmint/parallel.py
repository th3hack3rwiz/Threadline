"""Run slow network work (hosted AI calls, news searches, article reads) several at a time.

The hosted AI model answers one call in 5-30 s, but accepts a new call every NVIDIA_MIN_INTERVAL_S (1.6 s): running
calls one after another left it idle most of the time (Jensen Huang re-check, 2026-12-08: 70 % of the 105-minute
claims step was waiting for answers, one at a time). Pacing stays global (socmint/nvidia.py, news feeds, article
hosts), so running in parallel never sends requests faster than before - it only overlaps the waiting.

Results always come back in input order, so the analysis is the same as a sequential run.
"""
from __future__ import annotations

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Iterable, TypeVar

from .config import settings

T = TypeVar("T")
R = TypeVar("R")


def workers() -> int:
    return max(1, settings.nvidia_workers)


def pmap(fn: Callable[[T], R], items: Iterable[T], n_workers: int | None = None,
         on_done: Callable[[int], None] | None = None) -> list[R]:
    """[fn(x) for x in items], up to n_workers at a time. on_done(k) runs in the calling thread after each
    completion (k = number finished so far), for progress reporting. Exceptions are re-raised."""
    items = list(items)
    n = min(n_workers or workers(), len(items))
    if n <= 1:
        out = []
        for k, x in enumerate(items):
            out.append(fn(x))
            if on_done:
                on_done(k + 1)
        return out
    res: list[Any] = [None] * len(items)
    with ThreadPoolExecutor(max_workers=n, thread_name_prefix="threadline") as ex:
        futs = {ex.submit(fn, x): k for k, x in enumerate(items)}
        for k, f in enumerate(as_completed(futs)):
            res[futs[f]] = f.result()
            if on_done:
                on_done(k + 1)
    return res


class _Result:
    """A fully fetched cursor: safe to read after the lock is released."""
    __slots__ = ("_rows", "lastrowid", "rowcount", "description")

    def __init__(self, cur: sqlite3.Cursor):
        self.description = cur.description
        self._rows = cur.fetchall() if cur.description else []
        self.lastrowid = cur.lastrowid
        self.rowcount = cur.rowcount

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def fetchall(self):
        r, self._rows = self._rows, []
        return r

    def __iter__(self):
        return iter(self.fetchall())


class LockedConn:
    """One SQLite connection shared by worker threads: every statement runs under one lock and its rows are fetched
    before the lock is released (sqlite3 connections must not be used by two threads at the same moment)."""

    def __init__(self, conn: sqlite3.Connection):
        self.raw = conn.raw if isinstance(conn, LockedConn) else conn
        self.lock = conn.lock if isinstance(conn, LockedConn) else threading.RLock()

    def execute(self, sql: str, params=()):
        with self.lock:
            return _Result(self.raw.execute(sql, params))

    def executemany(self, sql: str, seq):
        with self.lock:
            return _Result(self.raw.executemany(sql, seq))

    def commit(self) -> None:
        with self.lock:
            self.raw.commit()

    def rollback(self) -> None:
        with self.lock:
            self.raw.rollback()

    def __getattr__(self, name: str):
        return getattr(self.raw, name)


def locked(fn: Callable[..., R], lock) -> Callable[..., R]:
    """fn running under lock (progress callbacks that write through the raw connection)."""
    def wrapped(*a, **k):
        with lock:
            return fn(*a, **k)
    return wrapped
