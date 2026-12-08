"""AI gateway: one hosted text model + one local embedding model.

- Text tasks (narrative titles, claim extraction, checkability, evidence stances, fact-check matching, relevance) go to
  NVIDIA Nemotron 3 Ultra (build.nvidia.com, see socmint/nvidia.py). The model only reads posts and evidence Threadline
  collected or retrieved; its answers are analytical assistance, never evidence on their own.
- Embeddings (cross-language similarity) come from bge-m3 running locally in Ollama.
- No model available -> callers use their deterministic fallback and label results accordingly.

Every structured call is validated against a Pydantic schema, cached by prompt hash (a re-run is reproducible and
free) and logged in the llm_calls table (provider, model, task, latency).
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from typing import TypeVar

import httpx
import numpy as np
from pydantic import BaseModel, ValidationError

from .config import settings
from .db import connect, utcnow

T = TypeVar("T", bound=BaseModel)

# evidence-judging tasks: temperature 0 (writing tasks such as titles and claim extraction use 0.3)
JUDGE_TASKS = {"factcheck_match", "news_stance", "stance", "claim_checkability", "allegation_match",
               "narrative_relevance", "narrative_focus", "post_conflict", "narrative_stance"}


class LLMGateway:
    BUSY_WAITS_S = (20, 45, 90)      # patience when the hosted model stays busy (only the refused call waits)

    def __init__(self, investigation_id: int | None = None, allow_llm: bool = True, conn=None,
                 model: str | None = None):
        self.investigation_id = investigation_id
        self.allow_llm = allow_llm
        self.model = model or settings.nvidia_model
        # Share the caller's DB connection: a second connection would block on its uncommitted writes.
        self.conn = conn
        self.http = httpx.Client(timeout=httpx.Timeout(180, connect=3))
        self._client = None
        self._client_lock = threading.Lock()
        self._status: dict | None = None
        self.errors: list[str] = []          # distinct failure reasons seen during this run
        self.tripped = False                 # set by callers to stop using the model for the rest of a run
        self.embed_failed = False
        self.successes = 0                   # real (uncached) answers
        self.cache_hits = 0                  # answers reused from an earlier identical call (still model output)
        self.failures = 0
        self.last_model: str | None = None   # model that produced the last structured answer

    # ---------- status ----------
    def status(self, refresh: bool = False) -> dict:
        if self._status is not None and not refresh:
            return self._status
        from . import nvidia
        st = {"ollama_reachable": False, "models": [], "embedding_model": settings.embedding_model,
              "embeddings_available": False, "llm_model": self.model,
              "provider": "nvidia" if (self.allow_llm and nvidia.configured() and self.model) else None}
        try:
            r = self.http.get(f"{settings.ollama_base}/api/tags", timeout=3)
            names = [m["name"] for m in r.json().get("models", [])]
            st.update(ollama_reachable=True, models=names,
                      embeddings_available=settings.embedding_model in names
                      or f"{settings.embedding_model}:latest" in names)
        except (httpx.HTTPError, ValueError):
            pass
        self._status = st
        return st

    @property
    def provider(self) -> str | None:
        return None if self.tripped else self.status()["provider"]

    @property
    def model_name(self) -> str | None:
        return self.model if self.provider else None

    @property
    def can_judge(self) -> bool:
        return self.provider is not None

    def _run_log(self, msg: str, level: str = "info") -> None:
        """Visible line in the investigation's Collection and analysis log. Best effort."""
        if self.conn is None or self.investigation_id is None:
            return
        try:
            self.conn.execute("INSERT INTO collection_log(investigation_id, ts, platform, level, message) "
                              "VALUES (?,?,?,?,?)", (self.investigation_id, utcnow(), None, level, msg))
            self.conn.commit()
        except sqlite3.Error:
            pass

    # ---------- embeddings ----------
    def embed(self, texts: list[str], batch: int = 32, release: bool = True) -> np.ndarray | None:
        """bge-m3 embeddings via the local Ollama (multilingual). None if unavailable (callers use TF-IDF).
        release=True unloads the embedding model after the last batch, giving its memory back."""
        if not self.allow_llm or self.embed_failed or not self.status()["embeddings_available"]:
            return None
        out: list[list[float]] = []
        try:
            for i in range(0, len(texts), batch):
                chunk = [t[:2000] or " " for t in texts[i:i + batch]]
                last = i + batch >= len(texts)
                body = {"model": settings.embedding_model, "input": chunk,
                        "keep_alive": 0 if (release and last) else "2m"}
                r = self.http.post(f"{settings.ollama_base}/api/embed", json=body)
                if r.status_code != 200:
                    raise RuntimeError(f"embedding HTTP {r.status_code}: {_ollama_error(r)}")
                out += r.json()["embeddings"]
        except (httpx.HTTPError, KeyError, ValueError, RuntimeError) as e:
            self.embed_failed = True
            msg = f"Embedding model failed ({str(e)[:160]}); TF-IDF similarity used instead."
            if msg not in self.errors:
                self.errors.append(msg)
            return None
        arr = np.asarray(out, dtype=np.float32)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        return arr / np.clip(norms, 1e-9, None)

    # ---------- structured generation ----------
    def structured(self, task: str, system: str, user: str, schema: type[T], max_tokens: int = 1200) -> T | None:
        """Cached answer, else the hosted model (thinking off, JSON schema). Busy -> wait and try again; still failing
        -> None (the step falls back to its deterministic rule for that item)."""
        if self.provider is None:
            return None
        from . import nvidia
        model = self.model
        key = hashlib.sha256(json.dumps(["nvidia", model, task, system, user, schema.model_json_schema()],
                                        sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        conn = self.conn or connect()
        try:
            row = conn.execute("SELECT response FROM llm_cache WHERE key=?", (key,)).fetchone()
            if row:
                try:
                    parsed = schema.model_validate_json(row["response"])
                    self._log(conn, "nvidia", model, task, key, 0, True, None, cached=True)
                    self.cache_hits += 1
                    self.last_model = model
                    return parsed
                except ValidationError:
                    pass
            with self._client_lock:
                if self._client is None:
                    self._client = nvidia.NvidiaJudge(model)
            err = ""
            for attempt in range(len(self.BUSY_WAITS_S) + 1):
                t0 = time.perf_counter()
                try:
                    temp = 0.0 if task in JUDGE_TASKS or task.startswith("news_") else 0.3
                    if attempt:
                        temp = max(temp, 0.5)                 # a retry must not repeat the same output
                    parsed = self._client.generate(system, user, schema, max_tokens=max(max_tokens, 1500),
                                                   temperature=temp)
                except nvidia.NvidiaBusy as e:
                    err = str(e)[:300]
                    self._log(conn, "nvidia", model, task, key, int((time.perf_counter() - t0) * 1000), False, err)
                    if attempt < len(self.BUSY_WAITS_S):
                        self._run_log(f"NVIDIA {model} busy ({err[:120]}); waiting "
                                      f"{self.BUSY_WAITS_S[attempt]} s and trying again.", "warning")
                        time.sleep(self.BUSY_WAITS_S[attempt])
                    continue
                except (ValidationError, RuntimeError, ValueError, httpx.HTTPError) as e:
                    err = str(e)[:300]
                    self._log(conn, "nvidia", model, task, key, int((time.perf_counter() - t0) * 1000), False, err)
                    if attempt == 0:
                        continue                       # one plain retry (e.g. JSON cut off)
                    break
                self._log(conn, "nvidia", model, task, key, int((time.perf_counter() - t0) * 1000), True, None)
                self.successes += 1
                self.last_model = model
                conn.execute("INSERT OR REPLACE INTO llm_cache(key, response, created_at) VALUES (?,?,?)",
                             (key, parsed.model_dump_json(), utcnow()))
                conn.commit()
                return parsed
            self.failures += 1
            if err and err not in self.errors:
                self.errors.append(err)
            self._run_log(f"NVIDIA {model} gave no usable answer for a {task} call ({err[:160]}); this item uses "
                          "the rule-based fallback.", "warning")
            return None
        finally:
            if conn is not self.conn:
                conn.close()

    def _log(self, conn, provider, model, task, key, latency, ok, error, cached=False) -> None:
        conn.execute(
            "INSERT INTO llm_calls(ts, investigation_id, provider, model, task, prompt_hash, latency_ms, cached, ok, error)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (utcnow(), self.investigation_id, provider, model, task, key[:16], latency, 1 if cached else 0,
             1 if ok else 0, error),
        )
        conn.commit()

    def close(self) -> None:
        self.http.close()


def _ollama_error(r: httpx.Response) -> str:
    try:
        msg = str(r.json().get("error", r.text))
    except ValueError:
        msg = r.text
    msg = " ".join(msg.split())
    if "out of memory" in msg or "failed to allocate" in msg or "unable to allocate" in msg:
        return "model could not be loaded - not enough free memory (close other applications)"
    return msg[:200]
