"""Genuine Codex CLI transport, with explicitly non-equivalent provenance.

This module never imitates Codex HTTP headers. A separately installed official
CLI makes the request. A fresh ephemeral process receives only the supplied
prompt and schema. Capability flags and event rejection are application-level
restrictions, not an OS firewall or proof of identical raw-API prompts.
"""
from __future__ import annotations

import copy
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import subprocess
import tempfile
import time
from urllib.parse import quote, quote_plus, urlsplit, urlunsplit

ADAPTER_VERSION = "1.1.0"
KEY_ENV = "LEGAL_BENCHMARK_CODEX_API_KEY"
WRAPPER = ("Return one complete JSON object matching the supplied output schema. "
           "Only the supplied context is available. Do not invoke tools, inspect "
           "files, or retrieve external information. The controller executes "
           "proposed courtroom actions separately.")
CODE_MODE_NOTICE = ("Code Mode is unavailable because code-mode host is disabled. "
                    "Code mode will fail closed; enable `features.code_mode_host` "
                    "and install `codex-code-mode-host`.")
LEGACY_VIEW_IMAGE_NOTICE = ("Codex is ignoring 1 unrecognized configuration setting. "
                            "Check for typos or deprecated settings.\n"
                            "  session-flags: `tools.view_image` is ignored.")
REQUIRED_FLAGS = {"--ignore-user-config", "--ephemeral", "--json", "--output-schema",
                  "--output-last-message", "--skip-git-repo-check", "--sandbox"}
REQUIRED_FEATURES = {"shell_tool", "unified_exec", "apps", "plugins", "hooks", "memories",
                     "multi_agent", "view_image", "skill_search", "skip_host_skill_discovery",
                     "unbounded_connection_retries"}
CAPABILITY_WORDS = re.compile(
    r"shell|exec|code_mode|js_repl|plugin|(^|_)apps?($|_)|browser|computer_use|"
    r"image_generation|view_image|skill|memor|multi_agent|agent_message|artifact|"
    r"workspace_dependencies|hooks|goals|tool|daemon_auto_start|chronicle|"
    r"realtime|request_permissions|request_rule|send_message|external_agent|"
    r"unbounded_connection_retries|step_model_switching|worktrees|guardian_conversation")
ENV_NAMES = {"PATH", "HOME", "CODEX_HOME", "USER", "LOGNAME", "LANG", "LANGUAGE", "LC_ALL",
             "LC_CTYPE", "TMPDIR", "TMP", "TEMP", "TZ", "SSL_CERT_FILE", "SSL_CERT_DIR",
             "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy"}


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value):
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _file_hash(path):
    result = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def _loads(text):
    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result
    def invalid_constant(value):
        raise ValueError("Non-finite JSON number")
    return json.loads(text, object_pairs_hook=pairs, parse_constant=invalid_constant)


def _redact(value, secrets=()):
    if isinstance(value, dict):
        return {_redact(k, secrets): _redact(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v, secrets) for v in value]
    if not isinstance(value, str):
        return value
    for secret in sorted(set(secrets), key=len, reverse=True):
        if not secret:
            continue
        for variant in {secret, quote(secret, safe=""), quote_plus(secret, safe=""),
                        json.dumps(secret, ensure_ascii=True)[1:-1],
                        json.dumps(secret, ensure_ascii=False)[1:-1]}:
            value = value.replace(variant, "[REDACTED]")
    value = re.sub(r"(?i)\bBearer\s+[^\s\"'<>]+", "Bearer [REDACTED]", value)
    value = re.sub(r"\bsk-[A-Za-z0-9_-]+", "[REDACTED]", value)
    value = re.sub(r"(?i)(https?://)[^\s/@]+:[^\s/@]+@", r"\1[REDACTED]@", value)
    value = re.sub(r'''(?i)((?:api[_-]?key|access[_-]?token|authorization|password|secret)["']?\s*[:=]\s*)["']?[^\s,;}]+''', r"\1[REDACTED]", value)
    value = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", value)
    return "".join(c for c in value if c in "\n\t" or ord(c) >= 32)


class CodexTransportError(RuntimeError):
    """Safe error text; evidence is redacted, usage is None when unknown."""
    def __init__(self, code, message, *, evidence=None, usage=None):
        super().__init__(message)
        self.code = code
        self.evidence = evidence or {}
        self.usage = usage


def transient_local_check_error(error, operation):
    """Prove a local inspection failed before any model invocation existed."""
    kind = ('timeout' if isinstance(error, subprocess.TimeoutExpired) else
            'os_error' if isinstance(error, OSError) and error.errno in {
                errno.EAGAIN, errno.ENOMEM, errno.ETIMEDOUT, errno.EINTR,
                errno.EMFILE, errno.ENFILE} else None)
    if kind is None:
        return None
    return CodexTransportError(
        "codex_local_check_transient", "Temporary local Codex inspection failure; no model invocation started.",
        evidence={"invocation_started": False, "local_check": {
            "policy": "local-check-v3.10", "operation": operation, "kind": kind,
            "errno": error.errno if kind == "os_error" else None}})


def is_transient_local_check(error):
    if not isinstance(error, CodexTransportError) or error.code != "codex_local_check_transient":
        return False
    evidence = error.evidence
    if not isinstance(evidence, dict) or set(evidence) != {"invocation_started", "local_check"} or evidence["invocation_started"] is not False:
        return False
    proof = evidence["local_check"]
    if (not isinstance(proof, dict) or set(proof) != {"policy", "operation", "kind", "errno"}
            or proof["policy"] != "local-check-v3.10"
            or proof["operation"] not in ("mcp", "capabilities")):
        return False
    return ((proof["kind"] == "timeout" and proof["errno"] is None)
            or (proof["kind"] == "os_error" and type(proof["errno"]) is int
                and proof["errno"] in {errno.EAGAIN, errno.ENOMEM, errno.ETIMEDOUT,
                                        errno.EINTR, errno.EMFILE, errno.ENFILE}))


class CodexTransport:
    def __init__(self, executable=None, endpoint="https://cf.api.fan/v1/responses", *,
                 key_env="PACKY_API_KEY", timeout=600):
        self.executable = executable or os.environ.get("CODEX_EXECUTABLE") or "codex"
        if not isinstance(self.executable, str) or not self.executable.strip():
            raise CodexTransportError("invalid_config", "Codex executable must be a nonempty path or command.")
        if not isinstance(key_env, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key_env):
            raise CodexTransportError("invalid_config", "Invalid provider credential environment variable name.")
        if isinstance(timeout, bool) or not isinstance(timeout, (float, int)) or not math.isfinite(timeout) or timeout <= 0:
            raise CodexTransportError("invalid_config", "Codex timeout must be a positive finite number.")
        try:
            parts = urlsplit(endpoint)
            if parts.scheme not in {"https", "http"} or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
                raise ValueError()
            path = parts.path.rstrip("/")
            if path.endswith("/responses"):
                path = path[:-len("/responses")]
            self.base_url = urlunsplit((parts.scheme, parts.netloc, path, "", ""))
        except (ValueError, TypeError, AttributeError):
            raise CodexTransportError("invalid_endpoint", "Provider URL must be an HTTP(S) base URL without embedded credentials, query or fragment.") from None
        self.key_env = key_env
        self.timeout = float(timeout)
        self._identity = None
        self._features = {}
        self._binary = None
        self._prepared_identity = None

    def _check_mcp(self, binary):
        """Check every invocation: an empty override cannot clear inherited maps."""
        try:
            with tempfile.TemporaryDirectory(prefix="legal-codex-mcp-check-") as directory:
                result = subprocess.run([binary, "mcp", "list", "--json"], cwd=directory,
                                        env=self._environment(), capture_output=True, timeout=20, check=False)
            if result.returncode or len(result.stdout) > 2_000_000:
                raise ValueError()
            servers = _loads(result.stdout)
            if not isinstance(servers, list):
                raise ValueError()
        except (OSError, subprocess.TimeoutExpired) as exc:
            transient = transient_local_check_error(exc, "mcp")
            if transient is not None:
                raise transient from None
            raise CodexTransportError("codex_mcp_check_failed", "Could not verify the configured MCP server list.") from None
        except (ValueError, UnicodeError):
            raise CodexTransportError("codex_mcp_check_failed", "Could not verify the configured MCP server list.") from None
        if servers:
            raise CodexTransportError("codex_mcp_config_unsupported", "This adapter requires a Codex host without configured MCP servers; existing configuration was not changed.")

    def _environment(self, key=None):
        # Preserve HOME/CODEX_HOME and managed policy boundaries unchanged.
        environment = {name: value for name, value in os.environ.items() if name in ENV_NAMES}
        if key is not None:
            environment[KEY_ENV] = key
        return environment

    def _settings(self, instructions_path="<role-instructions>", effort="<requested-effort>"):
        return {
            "model_provider": "legal_benchmark_cli",
            "model_providers.legal_benchmark_cli.name": "Legal benchmark genuine Codex CLI",
            "model_providers.legal_benchmark_cli.base_url": self.base_url,
            "model_providers.legal_benchmark_cli.env_key": KEY_ENV,
            "model_providers.legal_benchmark_cli.wire_api": "responses",
            "model_providers.legal_benchmark_cli.requires_openai_auth": False,
            "model_providers.legal_benchmark_cli.request_max_retries": 0,
            "model_providers.legal_benchmark_cli.stream_max_retries": 0,
            "model_providers.legal_benchmark_cli.stream_idle_timeout_ms": max(1, int(self.timeout * 1000)),
            "model_reasoning_effort": effort,
            "model_instructions_file": str(instructions_path),
            "project_doc_max_bytes": 0,
            "developer_instructions": WRAPPER,
            "web_search": "disabled", "approval_policy": "never",
            "memories.use_memories": False, "memories.generate_memories": False,
            "apps._default.enabled": False, "shell_environment_policy.inherit": "none",
            "analytics.enabled": False, "mcp_servers": {},
        }

    def _feature_args(self):
        arguments = []
        for name, stage in sorted(self._features.items()):
            if stage == "removed":
                continue
            if name == "skip_host_skill_discovery":
                arguments.extend(["--enable", name])
            elif CAPABILITY_WORDS.search(name):
                arguments.extend(["--disable", name])
        return arguments

    def _feature_disabled(self, name):
        arguments = self._feature_args()
        return ("--disable", name) in zip(arguments, arguments[1:])

    def _known_notice(self, message):
        # The obsolete setting is harmless only when the supported feature flag
        # independently disables the same capability. Other ignored settings
        # can invalidate isolation and must still be diagnosed.
        if message == LEGACY_VIEW_IMAGE_NOTICE and self._feature_disabled("view_image"):
            return True
        if message == CODE_MODE_NOTICE and self._feature_disabled("code_mode_host"):
            return True
        return (message.startswith("Under-development features enabled: skip_host_skill_discovery.") and
                "Under-development features are incomplete and may behave unpredictably." in message)

    def identity(self):
        """Inspect the local executable without making a model request."""
        if self._identity is not None:
            try:
                unchanged = _file_hash(self._binary) == self._identity["cli_sha256"]
            except OSError:
                unchanged = False
            if not unchanged:
                raise CodexTransportError("codex_identity_changed", "The bound Codex executable changed or disappeared; rebind the transport before continuing.")
            self._check_mcp(self._binary)
            return copy.deepcopy(self._identity)
        binary = shutil.which(self.executable)
        if not binary:
            raise CodexTransportError("codex_missing", "Official Codex CLI was not found; set CODEX_EXECUTABLE to its executable path.")
        binary = str(Path(binary).resolve())
        results = []
        try:
            initial_hash = _file_hash(binary)
            with tempfile.TemporaryDirectory(prefix="legal-codex-check-") as directory:
                for args in (("--version",), ("exec", "--help"), ("features", "list"), ("mcp", "list", "--json")):
                    result = subprocess.run([binary, *args], cwd=directory, env=self._environment(),
                                            capture_output=True, timeout=20, check=False)
                    if result.returncode or len(result.stdout) > 2_000_000:
                        raise CodexTransportError("codex_capability_check_failed", "Could not inspect required local Codex capabilities.")
                    results.append(result.stdout.decode("utf-8", "strict"))
            if _file_hash(binary) != initial_hash:
                raise CodexTransportError("codex_identity_changed", "Codex executable changed during its capability check.")
        except (OSError, subprocess.TimeoutExpired) as exc:
            transient = transient_local_check_error(exc, "capabilities")
            if transient is not None:
                raise transient from None
            raise CodexTransportError("codex_capability_check_failed", "Could not inspect the local Codex executable.") from None
        except UnicodeError:
            raise CodexTransportError("codex_capability_check_failed", "Could not inspect the local Codex executable.") from None
        version = re.search(r"\b(\d+)\.(\d+)\.(\d+)\b", results[0])
        if not version or tuple(map(int, version.groups())) < (0, 160, 0):
            raise CodexTransportError("codex_upgrade_required", "Codex CLI 0.160.0 or later is required for the isolation options.")
        if any(flag not in results[1] for flag in REQUIRED_FLAGS):
            raise CodexTransportError("codex_capability_missing", "Codex is missing a required non-interactive isolation option.")
        features = {}
        for line in results[2].splitlines():
            match = re.fullmatch(r"([a-z][a-z0-9_.]*)\s+(.+?)\s+(true|false)\s*", line)
            if match:
                features[match[1]] = match[2].strip()
        if not REQUIRED_FEATURES.issubset(features) or any(features[k] == "removed" for k in REQUIRED_FEATURES):
            raise CodexTransportError("codex_capability_missing", "Required Codex tool/skill isolation features are missing or removed.")
        try:
            servers = _loads(results[3])
            if not isinstance(servers, list):
                raise ValueError()
        except (ValueError, TypeError):
            raise CodexTransportError("codex_mcp_check_failed", "Could not verify the configured MCP server list.") from None
        if servers:
            raise CodexTransportError("codex_mcp_config_unsupported", "This adapter requires a Codex host without configured MCP servers; existing configuration was not changed.")
        self._binary, self._features = binary, features
        policy = {"settings": self._settings(), "feature_arguments": self._feature_args(),
                  "fixed_flags": sorted(REQUIRED_FLAGS), "sandbox": "read-only", "fresh_ephemeral_session": True,
                  "native_events_only": True, "max_output_tokens_enforced": False,
                  "adapter_version": ADAPTER_VERSION, "key_source": self.key_env}
        self._identity = {
            "transport": "codex_cli", "cli_version": version[0], "cli_sha256": initial_hash,
            "executable": binary, "adapter_version": ADAPTER_VERSION,
            "effective_config_sha256": _digest(policy), "base_url": self.base_url,
            "protocol_equivalent": False,
            "capabilities": {"required_flags": sorted(REQUIRED_FLAGS), "feature_stages": features,
                             "feature_arguments": self._feature_args(), "configured_mcp_count": 0},
            "configuration_policy": policy,
        }
        return copy.deepcopy(self._identity)

    def prepare_invocation(self):
        """Check isolation just before reservation; consume this proof once."""
        self._prepared_identity = None
        identity = self.identity()
        self._prepared_identity = copy.deepcopy(identity)
        return identity

    @staticmethod
    def _stop(process):
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                process.kill()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass

    @staticmethod
    def _usage(value):
        if not isinstance(value, dict):
            raise CodexTransportError("codex_usage_invalid", "Codex did not report a usage object.")
        result = {}
        for name in ("input_tokens", "output_tokens"):
            token_count = value.get(name)
            if type(token_count) is not int or token_count < 0:
                raise CodexTransportError("codex_usage_invalid", "Codex input/output usage is missing or malformed.")
            result[name] = token_count
        for original, parent, field, limit in (
                ("cached_input_tokens", "input_tokens_details", "cached_tokens", "input_tokens"),
                ("reasoning_output_tokens", "output_tokens_details", "reasoning_tokens", "output_tokens")):
            if original in value:
                number = value[original]
                if type(number) is not int or number < 0 or number > result[limit]:
                    raise CodexTransportError("codex_usage_invalid", "Codex detailed token usage is malformed or exceeds its subtotal.")
                result[parent] = {field: number}
        result["total_tokens"] = result["input_tokens"] + result["output_tokens"]
        result["attribution"] = {"source": "reported_codex_turn_usage_only", "total_tokens_source": "derived_input_plus_output"}
        return result

    def _event(self, event, state):
        if not isinstance(event, dict):
            raise CodexTransportError("codex_protocol_error", "Codex returned a non-object event.")
        state["native_events"].append(event)
        kind = event.get("type")
        if kind == "thread.started":
            if state["thread_started"] or not isinstance(event.get("thread_id"), str) or not event["thread_id"]:
                raise CodexTransportError("codex_protocol_error", "Invalid or duplicate Codex thread start.")
            state["thread_started"] = True
        elif kind == "turn.started":
            if not state["thread_started"] or state["turns_started"]:
                state["usage"] = None
                raise CodexTransportError("codex_multiple_turns", "Only one Codex turn is permitted per courtroom decision.")
            state["turns_started"] += 1
        elif kind == "turn.completed":
            state["completed_turns"] += 1
            if state["completed_turns"] != 1 or state["turns_started"] != 1:
                state["usage"] = None
                raise CodexTransportError("codex_multiple_turns", "Only one completed Codex turn is permitted per decision.")
            state["usage"] = self._usage(event.get("usage"))
        elif kind in {"item.started", "item.updated", "item.completed"}:
            item = event.get("item")
            if not isinstance(item, dict) or not isinstance(item.get("type"), str):
                raise CodexTransportError("codex_protocol_error", "Codex returned a malformed item.")
            item_type = item["type"]
            if item_type == "error":
                message = item.get("message")
                if kind != "item.completed" or not isinstance(message, str) or not isinstance(item.get("id"), str):
                    raise CodexTransportError("codex_protocol_error", "Codex returned a malformed diagnostic item.")
                state["diagnostics"].append({"category": "cli_notice", "message": message})
                if message.lower().startswith("model rerouted:"):
                    raise CodexTransportError("codex_model_rerouted", "Codex reported a model change; no fallback is accepted.")
                if message.lower().startswith("in-process app-server event stream lagged;"):
                    raise CodexTransportError("codex_event_stream_incomplete", "Codex reported lost events; the decision is not auditable.")
                if self._known_notice(message):
                    return
                if message == (f"Model metadata for `{state['requested_model']}` not found. Defaulting to fallback metadata; "
                               "this can degrade performance and cause issues."):
                    state["used_fallback_model_metadata"] = True
                    return
                raise CodexTransportError("codex_notice_requires_review", "Codex reported an unrecognized diagnostic; see redacted transport evidence.")
            if state["turns_started"] != 1 or state["completed_turns"]:
                raise CodexTransportError("codex_protocol_error", "Codex emitted an item outside the single active turn.")
            if item_type not in {"agent_message", "reasoning"}:
                raise CodexTransportError("codex_tool_use_blocked", "Codex emitted a forbidden tool or unsupported item; the process was stopped.")
            if item_type == "agent_message" and kind == "item.completed":
                if not isinstance(item.get("text"), str):
                    raise CodexTransportError("codex_protocol_error", "Completed Codex message has no text.")
                state["agent_messages"].append(item["text"])
        elif kind in {"error", "turn.failed"}:
            raise CodexTransportError("codex_request_failed", "Codex reported a failed request; see redacted native events.")
        else:
            raise CodexTransportError("codex_protocol_error", "Codex emitted an unsupported event; no decision was accepted.")

    def _run(self, args, prompt, directory, key, state):
        process = subprocess.Popen(args, cwd=directory, env=self._environment(key), stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        state["invocation_started"] = True
        pending = memoryview(prompt.encode("utf-8"))
        buffer, stderr = b"", b""
        total = 0
        started = time.monotonic()
        try:
            with selectors.DefaultSelector() as selector:
                for stream, name, mode in ((process.stdin, "stdin", selectors.EVENT_WRITE),
                                          (process.stdout, "stdout", selectors.EVENT_READ),
                                          (process.stderr, "stderr", selectors.EVENT_READ)):
                    os.set_blocking(stream.fileno(), False)
                    selector.register(stream, mode, name)
                while selector.get_map():
                    if time.monotonic() - started >= self.timeout:
                        raise CodexTransportError("codex_timeout", "Codex exceeded its wall-time limit; this invocation was stopped and the outer recovery policy will decide whether to retry.")
                    for entry, _ in selector.select(timeout=min(0.1, self.timeout)):
                        stream = entry.fileobj
                        if entry.data == "stdin":
                            try:
                                count = os.write(stream.fileno(), pending[:16384])
                                pending = pending[count:]
                            except BrokenPipeError:
                                pending = pending[:0]
                            if not pending:
                                selector.unregister(stream)
                                stream.close()
                            continue
                        chunk = os.read(stream.fileno(), 65536)
                        if not chunk:
                            selector.unregister(stream)
                            continue
                        if entry.data == "stderr":
                            state["stderr_bytes"] += len(chunk)
                            stderr = (stderr + chunk)[-65536:]
                            continue
                        total += len(chunk)
                        if total > 8_000_000:
                            raise CodexTransportError("codex_event_limit", "Codex event stream exceeded the byte limit; the process was stopped.")
                        buffer += chunk
                        while b"\n" in buffer:
                            raw, buffer = buffer.split(b"\n", 1)
                            if raw.strip():
                                try:
                                    event = _loads(raw)
                                except (ValueError, UnicodeError):
                                    state["malformed_stdout"] = raw.decode("utf-8", "replace")[:65536]
                                    raise CodexTransportError("codex_event_json_invalid", "Codex returned malformed JSONL.") from None
                                self._event(event, state)
                if buffer.strip():
                    try:
                        event = _loads(buffer)
                    except (ValueError, UnicodeError):
                        state["malformed_stdout"] = buffer.decode("utf-8", "replace")[:65536]
                        raise CodexTransportError("codex_event_json_invalid", "Codex returned malformed final JSONL.") from None
                    self._event(event, state)
                remaining = self.timeout - (time.monotonic() - started)
                if remaining <= 0:
                    raise CodexTransportError("codex_timeout", "Codex did not finish within the wall-time limit.")
                try:
                    returncode = process.wait(timeout=remaining)
                except subprocess.TimeoutExpired:
                    raise CodexTransportError("codex_timeout", "Codex did not finish within the wall-time limit.") from None
                state["exit_code"] = returncode
                if returncode:
                    raise CodexTransportError("codex_process_failed", "Codex exited unsuccessfully; see redacted transport diagnostics.")
                diagnostic_text = stderr.decode("utf-8", "replace")
                if self._feature_disabled("view_image"):
                    diagnostic_text = diagnostic_text.replace(LEGACY_VIEW_IMAGE_NOTICE, "")
                diagnostic = diagnostic_text.lower()
                if any(term in diagnostic for term in ("unrecognized configuration setting", "unknown feature", "error loading config")):
                    raise CodexTransportError("codex_config_rejected", "Codex ignored or rejected an isolation setting; the decision was not accepted.")
                if "model rerouted:" in diagnostic:
                    raise CodexTransportError("codex_model_rerouted", "Codex stderr reported a model change; no fallback is accepted.")
                if "event stream lagged" in diagnostic:
                    raise CodexTransportError("codex_event_stream_incomplete", "Codex stderr reported lost events; the decision is not auditable.")
                if state["completed_turns"] != 1 or state["usage"] is None:
                    raise CodexTransportError("codex_incomplete", "Codex exited without one complete, accounted model turn.")
                state["event_stream_complete"] = True
        finally:
            self._stop(process)
            state["_process_terminated"] = process.poll() is not None
            # Drain only bounded, already queued diagnostics after termination.
            try:
                while len(stderr) < 65536:
                    chunk = os.read(process.stderr.fileno(), 65536 - len(stderr))
                    if not chunk:
                        break
                    state["stderr_bytes"] += len(chunk)
                    stderr += chunk
            except (OSError, ValueError):
                pass
            state["stderr_tail"] = stderr.decode("utf-8", "replace")
            state["stderr_truncated"] = state["stderr_bytes"] > 65536
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()

    def call(self, body):
        identity = self._prepared_identity
        self._prepared_identity = None
        if identity is None:
            identity = self.identity()
        key = os.environ.get(self.key_env, "").strip()
        if not key:
            raise CodexTransportError("codex_key_missing", "The provider API key is not set; no model request was made.", evidence={**identity, "invocation_started": False})
        allowed = {"model", "instructions", "input", "reasoning", "max_output_tokens", "text", "store"}
        if not isinstance(body, dict) or set(body) - allowed:
            raise CodexTransportError("codex_body_unsupported", "Codex transport received unsupported request fields.")
        model, instructions, prompt = (body.get(k) for k in ("model", "instructions", "input"))
        if any(not isinstance(v, str) or not v.strip() for v in (model, instructions, prompt)):
            raise CodexTransportError("codex_body_invalid", "A model, explicit instructions and string input are required.")
        reasoning = body.get("reasoning")
        if not isinstance(reasoning, dict) or set(reasoning) != {"effort"} or reasoning["effort"] not in {"none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"}:
            raise CodexTransportError("codex_body_invalid", "Explicit supported reasoning effort is required.")
        limit = body.get("max_output_tokens")
        if type(limit) is not int or limit <= 0 or body.get("store", False) is not False:
            raise CodexTransportError("codex_body_invalid", "A positive output threshold and nonpersistent request are required.")
        text = body.get("text")
        text_format = text.get("format", {}) if isinstance(text, dict) else {}
        if (not isinstance(text, dict) or set(text) != {"format"} or not isinstance(text_format, dict) or
                set(text_format) - {"type", "name", "schema", "strict"} or
                text_format.get("type") != "json_schema" or text_format.get("strict") is not True or
                not isinstance(text_format.get("schema"), dict)):
            raise CodexTransportError("codex_body_invalid", "An explicit strict JSON schema is required.")
        try:
            body_text = _canonical(body)
            schema_text = _canonical(text_format["schema"])
        except (ValueError, TypeError, RecursionError):
            raise CodexTransportError("codex_body_invalid", "Request must be finite JSON data.") from None
        if key in body_text or json.dumps(key, ensure_ascii=False)[1:-1] in body_text:
            raise CodexTransportError("codex_secret_in_prompt", "A provider credential appeared in the request context; no request or prompt file was created.")
        state = {"requested_model": model, "native_events": [], "diagnostics": [], "agent_messages": [],
                 "usage": None, "completed_turns": 0, "turns_started": 0, "thread_started": False,
                 "invocation_started": False, "stderr_bytes": 0, "event_stream_complete": False}
        evidence = {**identity, "requested_model": model, "observed_model": None,
                    "model_identity_verified": False, "max_output_tokens_enforced": False,
                    "configured_max_output_tokens": limit, "output_limit_mode": "post_completion_validation_only",
                    "usage_source": "reported_codex_turn_usage_only", "total_tokens_source": "derived_input_plus_output",
                    "http_attempt_count": None, "fresh_ephemeral_session": True,
                    "instructions_sha256": hashlib.sha256(instructions.encode("utf-8")).hexdigest(),
                    "instructions_file_exact": True, "developer_wrapper": WRAPPER,
                    "cli_harness_context_may_differ": True, "event_evidence_redacted": True}
        started = time.monotonic()
        error = None
        output = None
        try:
            with tempfile.TemporaryDirectory(prefix="legal-codex-decision-") as directory:
                work = Path(directory)
                schema_path, instructions_path, output_path = (work / name for name in ("schema.json", "instructions.txt", "decision.json"))
                schema_path.write_text(schema_text, encoding="utf-8")
                instructions_path.write_text(instructions, encoding="utf-8")
                args = [self._binary, "exec", "--ignore-user-config", "--ephemeral", "--json",
                        "--skip-git-repo-check", "--sandbox", "read-only", "--color", "never", "--model", model,
                        "--output-schema", str(schema_path), "--output-last-message", str(output_path)]
                for setting, value in self._settings(instructions_path, reasoning["effort"]).items():
                    args.extend(["-c", f"{setting}={json.dumps(value, ensure_ascii=False)}"])
                args.extend(self._feature_args())
                args.append("-")
                self._run(args, prompt, directory, key, state)
                if output_path.is_symlink() or not output_path.is_file() or output_path.stat().st_size > 2_000_000:
                    raise CodexTransportError("codex_output_missing", "Codex did not produce a bounded final output file.")
                output = output_path.read_text(encoding="utf-8").strip()
                if not state["agent_messages"] or output != state["agent_messages"][-1].strip():
                    raise CodexTransportError("codex_output_mismatch", "Codex final output does not match its native completed message.")
                try:
                    value = _loads(output)
                    if not isinstance(value, dict):
                        raise ValueError()
                except (ValueError, UnicodeError):
                    raise CodexTransportError("codex_output_invalid", "Codex final message is not one strict JSON object.") from None
                if state["usage"]["output_tokens"] > limit:
                    raise CodexTransportError("codex_output_limit_exceeded", "CLI output exceeded the requested threshold; usage was recorded, but no decision was accepted.")
                if key in output:
                    raise CodexTransportError("codex_secret_in_output", "Codex output contained a credential; no decision was accepted.")
        except CodexTransportError as exc:
            error = exc
        except (OSError, UnicodeError, ValueError, TypeError) as exc:
            error = CodexTransportError("codex_execution_failed", "Local Codex invocation could not complete; no replacement response was created.")
        except BaseException as exc:
            # _run's finally terminates the child even on user cancellation.
            error = exc
        finally:
            evidence.update({k: v for k, v in state.items() if k not in {"agent_messages", "usage", "_process_terminated"}})
            evidence["usage_complete"] = state["usage"] is not None
            evidence["latency_seconds"] = round(time.monotonic() - started, 6)
            evidence = _redact(evidence, (key,))
        if error:
            if isinstance(error, CodexTransportError) and error.code == "codex_timeout":
                # Record the adapter's own timeout, never synthesize a native
                # server error or pretend a killed invocation had zero cost.
                evidence.update(local_failure_code="codex_timeout",
                                local_timeout_seconds=self.timeout,
                                local_process_terminated=state.get("_process_terminated") is True)
            error.evidence = evidence
            error.usage = copy.deepcopy(state["usage"])
            raise error from None
        return {"model": None, "status": "completed", "output_text": output,
                "usage": copy.deepcopy(state["usage"]), "_transport_evidence": evidence}

    __call__ = call
