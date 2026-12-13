"""Backends for the two candidates and the environment roles.

Packy gateway:  POST $PACKY_BASE_URL/responses   (OpenAI Responses API shape)
Ark  (Volc):    POST $ARK_BASE_URL/responses    (Responses API shape)

Rules:
- credentials only from environment variables (never logged, never written)
- every request carries an explicit `instructions` string
- structured output via text.format json_schema (strict)
- at most 3 concurrent requests per process (enforced by the caller's pool)
- exponential backoff on 429/5xx/timeout, max 4 attempts, each attempt ledgered
"""
from __future__ import annotations

import json
import os
import random
import time
import urllib.error
import urllib.request

MAX_ATTEMPTS = 4
DELAYS = [2, 5, 12, 25]


class BackendError(RuntimeError):
    def __init__(self, code, detail=""):
        self.code = code
        super().__init__(code + (": " + detail if detail else ""))


def _extract_text(payload: dict) -> str:
    out = payload.get("output")
    if isinstance(out, list):
        for item in out:
            if item.get("type") == "message":
                chunks = []
                for c in item.get("content", []):
                    if c.get("type") in ("output_text", "text") and c.get("text"):
                        chunks.append(c["text"])
                if chunks:
                    return "".join(chunks)
    # some gateways return chat-style
    if payload.get("output_text"):
        return payload["output_text"]
    raise BackendError("empty_response")


def _usage(payload: dict) -> dict:
    u = payload.get("usage") or {}
    return {
        "input_tokens": int(u.get("input_tokens") or 0),
        "output_tokens": int(u.get("output_tokens") or 0),
        "total_tokens": int(u.get("total_tokens") or 0),
        "cached_tokens": int(((u.get("input_tokens_details") or {}).get("cached_tokens")) or 0),
        "reasoning_tokens": int(((u.get("output_tokens_details") or {}).get("reasoning_tokens")) or 0),
    }


class ResponsesBackend:
    def __init__(self, provider: str, model: str, effort: str, ledger, *, max_output_tokens=8192,
                 store=None, timeout=300, role="env"):
        self.provider = provider
        self.model = model
        self.effort = effort
        self.ledger = ledger
        self.max_output_tokens = max_output_tokens
        self.store = store
        self.timeout = timeout
        self.role = role
        if provider == "packy":
            self.base = os.environ.get("PACKY_BASE_URL", "https://cf.api.fan/v1").rstrip("/")
            self.key = os.environ.get("PACKY_API_KEY")
        elif provider == "ark":
            self.base = os.environ.get("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3").rstrip("/")
            self.key = os.environ.get("ARK_API_KEY")
        else:
            raise ValueError("unknown_provider")
        if not self.key:
            raise BackendError("missing_credentials", provider)

    def call(self, instructions: str, input_text: str, schema: dict | None = None,
             schema_name: str = "out", role: str = "", tag: str = "") -> dict:
        if not instructions or not instructions.strip():
            raise BackendError("instructions_required")
        body = {
            "model": self.model,
            "instructions": instructions,
            "input": input_text,
            "reasoning": {"effort": self.effort},
            "max_output_tokens": self.max_output_tokens,
        }
        if self.store is False:
            body["store"] = False
        if schema is not None:
            body["text"] = {"format": {"type": "json_schema", "name": schema_name,
                                       "schema": schema, "strict": True}}
        data = json.dumps(body).encode()
        last = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            t0 = time.time()
            headers = {"Authorization": "Bearer " + self.key,
                       "Content-Type": "application/json"}
            # Honest client identification; both gateways accept it (verified on 003).
            headers["User-Agent"] = "maxloop-legal-benchmark/1.0"
            req = urllib.request.Request(self.base + "/responses", data=data, method="POST",
                                         headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    payload = json.loads(resp.read().decode())
                text = _extract_text(payload)
                usage = _usage(payload)
                self.ledger.add(provider=self.provider, model=self.model, effort=self.effort,
                                role=role, tag=tag, attempt=attempt, ok=True,
                                seconds=round(time.time() - t0, 2), **usage)
                return {"text": text, "usage": usage, "raw_id": payload.get("id")}
            except urllib.error.HTTPError as e:
                detail = ""
                try:
                    detail = e.read().decode()[:400]
                except Exception:
                    pass
                # 403 here is the gateway's transient "anomalous client" gate; retry a few times
                retryable = e.code in (403, 408, 409, 429) or e.code >= 500
                self.ledger.add(provider=self.provider, model=self.model, effort=self.effort,
                                role=role, tag=tag, attempt=attempt, ok=False,
                                status=e.code, seconds=round(time.time() - t0, 2),
                                total_tokens=0)
                if not retryable or attempt == MAX_ATTEMPTS:
                    raise BackendError(f"http_{e.code}", detail)
                if e.code == 403:
                    time.sleep(5 * attempt)
                last = e.code
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                self.ledger.add(provider=self.provider, model=self.model, effort=self.effort,
                                role=role, tag=tag, attempt=attempt, ok=False,
                                status="network", seconds=round(time.time() - t0, 2),
                                total_tokens=0)
                last = "network"
                if attempt == MAX_ATTEMPTS:
                    raise BackendError("network", str(e)[:200])
            time.sleep(DELAYS[min(attempt - 1, len(DELAYS) - 1)] + random.random())
        raise BackendError("exhausted", str(last))

    def json_call(self, instructions: str, input_text: str, schema: dict,
                  schema_name="out", role="", tag="") -> dict:
        r = None
        for i in range(2):
            r = self.call(instructions, input_text, schema, schema_name, role, tag)
            try:
                return json.loads(r["text"])
            except json.JSONDecodeError:
                if i == 1:
                    raise BackendError("schema_parse_failed", r["text"][:300])
                instructions = instructions + "\n上次输出不是合法 JSON。只输出一个符合 schema 的 JSON 对象。"
        raise BackendError("schema_parse_failed")


def candidate(provider: str, ledger, effort="medium"):
    model = "gpt-5.6-sol" if provider == "packy" else "doubao-seed-evolving"
    # Ark counts reasoning against max_output_tokens; keep it generous.
    mot = 16384 if provider == "packy" else 32768
    return ResponsesBackend(provider, model, effort, ledger, max_output_tokens=mot,
                            store=(False if provider == "ark" else None))


def environment(provider: str, ledger, *, role="env", effort="medium"):
    model = "gpt-6.1-sol" if provider == "packy" else "doubao-seed-evolving"
    return ResponsesBackend(provider, model, effort, ledger, max_output_tokens=8192, role=role)


def scorer(provider: str, ledger):
    model = "gpt-6-sol" if provider == "packy" else "doubao-seed-evolving"
    mot = 16384 if provider == "packy" else 32768
    return ResponsesBackend(provider, model, "high", ledger, max_output_tokens=mot)
