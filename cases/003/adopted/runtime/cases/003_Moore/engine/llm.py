"""LLM 客户端：Packy（GPT）与火山方舟（Seed）的 Responses API 兼容封装。

设计要点：
- 每个请求显式传 instructions（API 说明里的坑）。
- 统一 json_schema 结构化输出；解析失败只重做一次。
- 429/5xx/超时指数退避，最多 4 次尝试。
- 每次调用写 usage_ledger.jsonl（不含 key、不含正文）。
- 进程内并发上限 3（信号量）。
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAX_CONCURRENCY = 3
RETRY_CODES = {429, 500, 502, 503, 504}


class LLMError(RuntimeError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


@dataclass
class Usage:
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    calls: int = 0

    def add(self, other: "Usage") -> None:
        self.input_tokens += other.input_tokens
        self.cached_tokens += other.cached_tokens
        self.output_tokens += other.output_tokens
        self.reasoning_tokens += other.reasoning_tokens
        self.calls += other.calls

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens

    def as_dict(self) -> dict:
        return {
            "input_tokens": self.input_tokens,
            "cached_tokens": self.cached_tokens,
            "output_tokens": self.output_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "calls": self.calls,
            "total_tokens": self.total,
        }


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def value_hash(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


class UsageLedger:
    """线程安全的 JSONL 记账。只记录元数据，不记录正文与凭据。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.usage = Usage()

    def record(self, row: dict, usage: Usage) -> None:
        with self._lock:
            self.usage.add(usage)
            row = dict(row)
            row["input_tokens"] = usage.input_tokens
            row["cached_tokens"] = usage.cached_tokens
            row["output_tokens"] = usage.output_tokens
            row["reasoning_tokens"] = usage.reasoning_tokens
            row["total_tokens"] = usage.total
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


@dataclass
class ClientConfig:
    provider: str            # "packy" | "ark"
    base_url: str
    api_key: str = field(repr=False)
    model: str
    effort: str = "medium"
    max_output_tokens: int = 16384
    timeout: int = 240
    store: bool = False

    @classmethod
    def from_env(cls, provider: str, model: str, effort: str = "medium") -> "ClientConfig":
        if provider == "packy":
            base = os.environ.get("PACKY_BASE_URL", "https://cf.api.fan/v1").rstrip("/")
            key = os.environ.get("PACKY_API_KEY", "")
        elif provider == "ark":
            base = os.environ.get("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3").rstrip("/")
            key = os.environ.get("ARK_API_KEY", "")
        else:
            raise LLMError("unknown_provider", provider)
        if not key:
            raise LLMError("missing_key", f"{provider} key not in environment")
        max_out = 32768 if provider == "ark" else 16384
        timeout = 900 if provider == "ark" else 300
        return cls(provider=provider, base_url=base, api_key=key, model=model,
                   effort=effort, max_output_tokens=max_out, timeout=timeout)

    def identity(self) -> dict:
        return {"provider": self.provider, "model": self.model, "effort": self.effort}


def _extract_output_text(payload: dict) -> str:
    texts: list[str] = []
    for item in payload.get("output", []):
        if item.get("type") != "message":
            continue
        for content in item.get("content", []):
            if content.get("type") in ("output_text", "text"):
                texts.append(content.get("text", ""))
    if not texts:
        # 有些网关把 refusal 或空回复放在 output_text 顶层
        if isinstance(payload.get("output_text"), str):
            return payload["output_text"]
        raise LLMError("empty_output", canonical(payload)[:500])
    return "".join(texts)


def _usage_from(payload: dict) -> Usage:
    u = payload.get("usage") or {}
    details = u.get("input_tokens_details") or {}
    out_details = u.get("output_tokens_details") or {}
    return Usage(
        input_tokens=int(u.get("input_tokens") or 0),
        cached_tokens=int(details.get("cached_tokens") or 0),
        output_tokens=int(u.get("output_tokens") or 0),
        reasoning_tokens=int(out_details.get("reasoning_tokens") or 0),
        calls=1,
    )


class LLMClient:
    """单模型客户端，带重试与记账。"""

    _sem = threading.Semaphore(MAX_CONCURRENCY)

    def __init__(self, config: ClientConfig, ledger: UsageLedger, role: str,
                 log_path: Path | None = None):
        self.config = config
        self.ledger = ledger
        self.role = role
        self.log_path = Path(log_path) if log_path else None

    def _request(self, payload: dict) -> dict:
        url = f"{self.config.base_url}/responses"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST")
        req.add_header("Authorization", f"Bearer {self.config.api_key}")
        req.add_header("Content-Type", "application/json")
        # 如实标识客户端；不冒充其他客户端（协调人指令，2026-10-19）。
        req.add_header("User-Agent", "maxloop-legal-benchmark/1.0")
        try:
            with urllib.request.urlopen(req, timeout=self.config.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "ignore")[:1000]
            except Exception:
                pass
            raise LLMError(f"http_{e.code}", body) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise LLMError("transport", str(e)) from None

    def call(self, instructions: str, user_input: str, schema: dict | None = None,
             schema_name: str = "action", effort: str | None = None,
             max_output_tokens: int | None = None) -> tuple[str, Usage]:
        if not instructions or not instructions.strip():
            raise LLMError("instructions_required", "显式 instructions 不能为空")
        effort = effort or self.config.effort
        payload: dict[str, Any] = {
            "model": self.config.model,
            "instructions": instructions,
            "input": user_input,
            "reasoning": {"effort": effort},
            "max_output_tokens": max_output_tokens or self.config.max_output_tokens,
        }
        if schema is not None:
            payload["text"] = {"format": {"type": "json_schema", "name": schema_name,
                                          "schema": schema, "strict": True}}
        if self.config.provider == "ark":
            payload["store"] = False
        req_hash = value_hash({"m": self.config.model, "i": instructions, "u": user_input,
                               "s": schema, "e": effort})
        last_err: Exception | None = None
        for attempt in range(4):
            started = time.time()
            try:
                with self._sem:
                    resp = self._request(payload)
            except LLMError as e:
                last_err = e
                retryable = e.code.startswith("http_") and int(e.code.split("_")[1]) in RETRY_CODES
                retryable = retryable or e.code in {"transport"}
                # 网关对"客户端异常"返回 403 时可能只是瞬时限流：冷却后重试一次
                if e.code == "http_403" and attempt < 2:
                    retryable = True
                    time.sleep(20 + 10 * attempt)
                self.ledger.record({
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "role": self.role, "model": self.config.model, "effort": effort,
                    "request_hash": req_hash, "attempt": attempt, "ok": False,
                    "error": e.code, "latency_ms": int((time.time() - started) * 1000),
                }, Usage())
                if not retryable or attempt == 3:
                    raise
                time.sleep((2 ** attempt) + random.random())
                continue
            text = _extract_output_text(resp)
            usage = _usage_from(resp)
            self.ledger.record({
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "role": self.role, "model": self.config.model, "effort": effort,
                "request_hash": req_hash, "attempt": attempt, "ok": True,
                "latency_ms": int((time.time() - started) * 1000),
            }, usage)
            if self.log_path:
                with self.log_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps({"role": self.role, "model": self.config.model,
                                        "request_hash": req_hash,
                                        "input_chars": len(user_input),
                                        "instructions_chars": len(instructions),
                                        "output": text,
                                        "usage": usage.as_dict()}, ensure_ascii=False) + "\n")
            return text, usage
        raise last_err or LLMError("unknown")

    def json_call(self, instructions: str, user_input: str, schema: dict,
                  schema_name: str = "action", effort: str | None = None,
                  max_output_tokens: int | None = None) -> dict:
        text, _ = self.call(instructions, user_input, schema, schema_name, effort,
                            max_output_tokens)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # 重做一次
            text, _ = self.call(instructions, user_input, schema, schema_name, effort,
                                max_output_tokens)
            try:
                return json.loads(text)
            except json.JSONDecodeError as e:
                raise LLMError("bad_json", str(e)) from None
