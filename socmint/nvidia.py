"""NVIDIA build.nvidia.com free trial endpoint (Nemotron 3 Ultra by default, NVIDIA_MODEL): Threadline's only text model.
It reads posts and evidence Threadline collected or retrieved and returns schema-validated JSON. OpenAI-compatible
chat completions.

- Thinking is switched off (chat_template_kwargs.enable_thinking=false): with thinking on, the reply budget went to
  hidden reasoning and the JSON came back cut off; off, a call takes ~1 s.
- JSON is forced with response_format json_schema; every free-text field gets a maxLength (capped_schema).
- Judge tasks run at temperature 0; writing tasks (claim extraction, titles) at 0.3 - at 0 Ultra fell into
  repetition loops ("2024 2023 2022 ...") until the token limit.
- Pacing NVIDIA_MIN_INTERVAL_S (trial limit ~40 requests/minute; bursts of ~8 calls in 2 s get HTTP 429), shared by
  all threads; NVIDIA_WORKERS calls may be in flight at once (an answer takes 5-30 s). HTTP 429 -> every thread
  pauses briefly (COOL_DOWN_S), the refused call waits longer and retries, then NvidiaBusy.
- Trial terms: for prototyping/evaluation; production use needs an NVIDIA AI Enterprise licence.
"""
from __future__ import annotations

import copy
import random
import threading
import time
from typing import TypeVar

import httpx
from pydantic import BaseModel

from .config import settings

T = TypeVar("T", bound=BaseModel)
URL = "https://integrate.api.nvidia.com/v1/chat/completions"
RETRY_WAITS_S = (5, 15, 30)
COOL_DOWN_S = 3.0          # all workers pause this long after a 429 (was the full retry wait: stalled every worker)
_lock = threading.Lock()
_last_call: dict[str, float] = {}
_cool_until: dict[str, float] = {}      # after "too many requests" EVERY worker waits, not only the one refused


class NvidiaBusy(RuntimeError):
    """Rate limit or overload that did not clear after the retries."""


def configured() -> bool:
    return bool(settings.nvidia_api_key)


QUERY_MAX_CHARS = 100     # keyword fields: Ultra looped "2024 2023 2022 ..." in search_query until the token limit
TEXT_MAX_CHARS = 600


def capped_schema(schema: type[BaseModel]) -> dict:
    """The JSON schema with a maxLength on every free-text field, enforced by the server's guided decoding: a
    repetition loop is cut off and the model must close the field and go on."""
    sc = copy.deepcopy(schema.model_json_schema())

    def walk(o, name: str = "") -> None:
        if isinstance(o, dict):
            if o.get("type") == "string" and "enum" not in o and "maxLength" not in o:
                o["maxLength"] = QUERY_MAX_CHARS if "query" in name else TEXT_MAX_CHARS
            for k, v in o.items():
                walk(v, name if k in ("properties", "items", "anyOf", "$defs", "allOf") else k)
        elif isinstance(o, list):
            for v in o:
                walk(v, name)
    walk(sc)
    return sc


class NvidiaJudge:
    def __init__(self, model: str):
        self.model = model
        self.http = httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0))

    def _pace(self) -> None:
        """At most one new request per NVIDIA_MIN_INTERVAL_S across all threads, and none during a cool-down."""
        with _lock:
            start = max(_last_call.get(self.model, 0.0) + settings.nvidia_min_interval_s,
                        _cool_until.get(self.model, 0.0))
            wait = start - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            _last_call[self.model] = time.monotonic()

    def _cool_down(self, seconds: float) -> None:
        with _lock:
            _cool_until[self.model] = max(_cool_until.get(self.model, 0.0), time.monotonic() + seconds)

    def generate(self, system: str, user: str, schema: type[T], max_tokens: int = 800, temperature: float = 0.0) -> T:
        body = {"model": self.model, "temperature": temperature, "top_p": 0.9 if temperature else 1.0,
                "max_tokens": max_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "chat_template_kwargs": {"enable_thinking": False},
                "response_format": {"type": "json_schema",
                                    "json_schema": {"name": schema.__name__, "schema": capped_schema(schema)}}}
        headers = {"Authorization": f"Bearer {settings.nvidia_api_key}", "Accept": "application/json"}
        last = ""
        for attempt in range(len(RETRY_WAITS_S) + 1):
            self._pace()
            try:
                r = self.http.post(URL, json=body, headers=headers)
            except httpx.HTTPError as e:
                last = f"network: {e}"
            else:
                if r.status_code == 200:
                    content = (r.json().get("choices") or [{}])[0].get("message", {}).get("content") or ""
                    return schema.model_validate_json(content)
                last = f"HTTP {r.status_code}: {r.text[:200]}"
                if r.status_code not in (429, 500, 502, 503, 504):
                    raise RuntimeError(f"NVIDIA {self.model}: {last}")
            if attempt < len(RETRY_WAITS_S):
                if last.startswith("HTTP 429"):
                    self._cool_down(COOL_DOWN_S)                    # a short shared pause; the refused call waits longer
                time.sleep(RETRY_WAITS_S[attempt] + random.uniform(0, 2))
        raise NvidiaBusy(f"NVIDIA {self.model}: {last}")
