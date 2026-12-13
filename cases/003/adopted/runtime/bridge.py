"""Transport-only bridge for the unmodified senior case programs.

Packy uses the genuine Codex CLI. Ark keeps its original HTTP request body.
This changes the transport/harness, not the case rules or scoring definitions.
There is no courtroom checkpoint/replay implementation in this module.
"""
from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from codex_transport import CodexTransport, CodexTransportError

PROTOCOL = "senior-original-transport-bridge-1"
DEFAULT_CODEX = "/srv/example-user/legal_agent_codex_030/legal_court_agent/.tools/codex"


class TransportAbort(BaseException):
    """Never let an API failure become a scored pass/rejected lawyer action."""
    def __init__(self, code, detail):
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(f"{self.code}: {self.detail}")


class ResponseProblem(Exception):
    def __init__(self, code, message):
        self.code = str(code)
        super().__init__(message)


class JsonResponse(io.BytesIO):
    """Small urlopen-compatible response, containing the accepted JSON body."""
    status = 200
    code = 200

    def __init__(self, payload, url):
        super().__init__(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        self.url = url
        self.headers = {"Content-Type": "application/json"}

    def getcode(self):
        return self.status

    def geturl(self):
        return self.url


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _redact(value):
    if isinstance(value, dict):
        return {str(k): _redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v) for v in value]
    if not isinstance(value, str):
        return value
    for key in ("PACKY_API_KEY", "ARK_API_KEY", "LEGAL_BENCHMARK_CODEX_API_KEY"):
        secret = os.environ.get(key)
        if secret:
            value = value.replace(secret, "[REDACTED]")
    value = re.sub(r"(?i)Bearer\s+[^\s\"',}]+", "Bearer [REDACTED]", value)
    return value


def _endpoint(variable, default):
    base = os.environ.get(variable, default).rstrip("/")
    parts = urlsplit(base)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise TransportAbort("invalid_endpoint", variable + " must be an HTTPS base URL without credentials/query/fragment")
    return base + "/responses"


def _failure(error):
    """Inspect native provider diagnostics before classifying any retry."""
    code = getattr(error, "code", type(error).__name__)
    evidence = getattr(error, "evidence", None)
    detail = str(error)
    if isinstance(error, urllib.error.HTTPError):
        try:
            detail = error.read().decode("utf-8", "replace")[:12000]
        except Exception:
            pass
    if evidence:
        detail += " " + json.dumps(evidence, ensure_ascii=False, default=str)
    lower = detail.lower()
    status = error.code if isinstance(error, urllib.error.HTTPError) else None
    if status is None:
        match = re.search(r"(?:unexpected status[ :]*|http(?: status)?[ :_]*|status(?: code)?[ :_=]*)([45]\d{2})", lower)
        if match:
            status = int(match.group(1))
    fatal_code = any(word in str(code).lower() for word in ("tool", "identity", "security", "credential", "schema", "notice_requires_review"))
    permanent = (fatal_code or status in {400, 401, 403, 404, 405, 422}
                 or any(s in lower for s in ("额度不足", "insufficient quota", "insufficient_quota", "invalid api key", "invalid_api_key", "unauthorized")))
    transient = False
    if not permanent:
        transient = (status in {408, 409, 425, 429} or (status is not None and 500 <= status <= 599)
                     or isinstance(error, (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException))
                     or code in {"codex_timeout", "codex_local_check_transient"}
                     or (code in {"codex_request_failed", "codex_process_failed", "codex_execution_failed"}
                         and any(s in lower for s in ("stream disconnected", "stream_disconnected", "connection reset", "connection refused", "timed out", "overload", "capacity", "temporarily unavailable"))))
    return {"error_code": str(code), "http_status": status, "retryable": bool(transient),
            "detail": _redact(detail[:24000]), "transport_evidence": _redact(evidence),
            "usage": getattr(error, "usage", None)}


class Bridge:
    def __init__(self, log_path, *, executable=None, timeout=900, max_attempts=8, heartbeat=30):
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.executable = executable or os.environ.get("CODEX_EXECUTABLE") or DEFAULT_CODEX
        self.timeout = max(900, float(timeout))
        self.max_attempts = int(max_attempts)
        self.heartbeat = float(heartbeat)
        if not 1 <= self.max_attempts <= 20 or self.heartbeat <= 0:
            raise ValueError("invalid bridge retry/heartbeat configuration")
        self.endpoints = {
            _endpoint("PACKY_BASE_URL", "https://cf.api.fan/v1"): "packy",
            _endpoint("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3"): "ark",
        }
        if len(self.endpoints) != 2:
            raise TransportAbort("ambiguous_endpoint", "Packy and Ark endpoints must differ")
        self._original = urllib.request.urlopen
        self._log_lock = threading.Lock()
        self._patched_open = self.urlopen

    def _log(self, value):
        value = _redact({"protocol": PROTOCOL, "time": time.time(), **value})
        with self._log_lock:
            with self.log_path.open("a", encoding="utf-8") as stream:
                stream.write(_canonical(value) + "\n")

    @staticmethod
    def _validate_response(payload, body, provider):
        if not isinstance(payload, dict):
            raise ResponseProblem("response_not_object", "Provider response must be a JSON object")
        if payload.get("error") is not None:
            error = payload["error"]
            raise ResponseProblem(error.get("code", "provider_error") if isinstance(error, dict) else "provider_error", _canonical(error))
        if payload.get("status") not in (None, "completed"):
            raise ResponseProblem("incomplete_output", "Provider status: " + str(payload.get("status")))
        observed = payload.get("model")
        requested = body["model"]
        alias = provider == "ark" and (requested, observed) == ("doubao-seed-evolving", "doubao-seed-evolving-latest-version")
        if observed is not None and observed != requested and not alias:
            raise ResponseProblem("model_identity_mismatch", f"requested={requested}; reported={observed}")
        usage = payload.get("usage")
        if not isinstance(usage, dict) or any(type(usage.get(k)) is not int or usage[k] < 0 for k in ("input_tokens", "output_tokens")):
            raise ResponseProblem("usage_missing", "No complete input/output token usage was returned")
        return {"requested_model": requested, "reported_model": observed,
                "identity_verified": observed is not None,
                "known_seed_alias": alias}

    def urlopen(self, url, data=None, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, **kwargs):
        endpoint = url.full_url if isinstance(url, urllib.request.Request) else str(url)
        provider = self.endpoints.get(endpoint)
        if provider is None:
            return self._original(url, data=data, timeout=timeout, **kwargs)
        request_data = data if data is not None else getattr(url, "data", None)
        try:
            body = json.loads(request_data)
            if not isinstance(body, dict) or not isinstance(body.get("model"), str) or not body["model"].strip():
                raise ValueError("explicit model required")
            original_request = _canonical(body)
        except Exception as error:
            raise TransportAbort("invalid_request", _redact(str(error))) from None
        request_hash = hashlib.sha256(original_request.encode("utf-8")).hexdigest()
        if any(os.environ.get(k) and os.environ[k] in original_request for k in ("PACKY_API_KEY", "ARK_API_KEY")):
            raise TransportAbort("credential_in_prompt", "Provider credential found in request context")
        actual_timeout = max(self.timeout, float(timeout)) if isinstance(timeout, (float, int)) else self.timeout
        label = f"{provider} / {body['model']} | request={request_hash[:12]}"
        for attempt in range(1, self.max_attempts + 1):
            started = time.monotonic()
            stop = threading.Event()
            def pulse():
                while not stop.wait(self.heartbeat):
                    print(f"[waiting response] {label} | {time.monotonic()-started:.0f}s / {actual_timeout:.0f}s", flush=True)
            worker = threading.Thread(target=pulse, daemon=True)
            worker.start()
            print(f"[call] {label} | attempt={attempt}/{self.max_attempts}", flush=True)
            self._log({"status": "started", "provider": provider, "model": body["model"], "request_sha256": request_hash,
                       "attempt": attempt, "configured_output_limit": body.get("max_output_tokens")})
            payload = None
            try:
                if provider == "packy":
                    # The exact original instructions, input and schema are passed on.
                    # Codex adds its own disclosed CLI harness; no protocol-equivalence claim.
                    client = CodexTransport(executable=self.executable, endpoint=endpoint, key_env="PACKY_API_KEY", timeout=actual_timeout)
                    payload = client.call(body)
                else:
                    with self._original(url, data=data, timeout=actual_timeout, **kwargs) as response:
                        payload = json.loads(response.read().decode("utf-8"))
                identity = self._validate_response(payload, body, provider)
                self._log({"status": "completed", "provider": provider, "model": body["model"],
                           "request_sha256": request_hash, "attempt": attempt,
                           "seconds": round(time.monotonic()-started, 3), "usage": payload["usage"],
                           "usage_unknown": False, "model_observation": identity,
                           "transport_evidence": payload.get("_transport_evidence"),
                           "court_state_advanced_by_bridge": False})
                print(f"[call complete] {label} | {time.monotonic()-started:.1f}s", flush=True)
                return JsonResponse(payload, endpoint)
            except Exception as error:
                failure = _failure(error)
                usage = failure.pop("usage")
                if usage is None and isinstance(payload, dict):
                    usage = payload.get("usage")
                self._log({"status": "failed", "provider": provider, "model": body["model"],
                           "request_sha256": request_hash, "attempt": attempt,
                           "seconds": round(time.monotonic()-started, 3), "usage": usage,
                           "usage_unknown": not (isinstance(usage, dict) and all(type(usage.get(k)) is int and usage[k] >= 0 for k in ("input_tokens", "output_tokens"))),
                           "court_state_advanced_by_bridge": False, **failure})
                print(f"[call failed] {label} | {failure['error_code']}: {failure['detail'][:1200]}", flush=True)
                if not failure["retryable"] or attempt == self.max_attempts:
                    raise TransportAbort(failure["error_code"], failure["detail"]) from None
            finally:
                stop.set()
                worker.join(timeout=1)
            delay = min(120, 10 * (2 ** (attempt-1)))
            print(f"[retry] {label} | same request after {delay}s; no lawyer action accepted", flush=True)
            remaining = float(delay)
            while remaining > 0:
                interval = min(remaining, self.heartbeat)
                time.sleep(interval)
                remaining -= interval
                if remaining > 0:
                    print(f"[retry waiting] {label} | next attempt in {remaining:.0f}s", flush=True)
        raise TransportAbort("retry_exhausted", "No accepted response")

    def install(self):
        if getattr(urllib.request.urlopen, "__self__", None) is not None and isinstance(getattr(urllib.request.urlopen, "__self__", None), Bridge):
            raise RuntimeError("A transport bridge is already installed")
        urllib.request.urlopen = self._patched_open
        self._log({"status": "bridge_installed", "packy_transport": "official_codex_cli",
                   "ark_transport": "original_http", "protocol_equivalent": False,
                   "court_resume_supported_by_bridge": False, "timeout_seconds": self.timeout,
                   "max_attempts": self.max_attempts, "heartbeat_seconds": self.heartbeat,
                   "note": "No case/rubric changes. Codex harness differs from raw HTTP. Application tool restrictions are not an OS firewall."})
        return self

    def uninstall(self):
        if urllib.request.urlopen is self._patched_open:
            urllib.request.urlopen = self._original


def install(log_path, *, executable=None, timeout=900, max_attempts=8, heartbeat=30):
    return Bridge(log_path, executable=executable, timeout=timeout, max_attempts=max_attempts, heartbeat=heartbeat).install()
