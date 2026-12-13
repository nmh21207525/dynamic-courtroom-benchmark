#!/usr/bin/env python3
"""One fresh interpreter per original script; case source is never patched."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import runpy
import sys
import time
import urllib.request
import uuid

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def preflight(out: Path):
    from bridge import _redact
    checks = []
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}},
              "required": ["ok"], "additionalProperties": False}
    for role, provider, model, effort in (
        ("lawyer_gpt", "packy", "gpt-5.6-sol", "medium"),
        ("environment", "packy", "gpt-6.1-sol", "high"),
        ("grader_gpt", "packy", "gpt-6-sol", "high"),
        ("lawyer_seed", "ark", "doubao-seed-evolving", "medium"),
        ("grader_seed", "ark", "doubao-seed-evolving", "high"),
    ):
        base = os.environ[provider.upper() + "_BASE_URL"].rstrip("/")
        body = {"model": model, "instructions": "Return exactly the JSON object {\"ok\":true}.",
                "input": "Transport check " + uuid.uuid4().hex,
                "reasoning": {"effort": effort}, "max_output_tokens": 16384,
                "text": {"format": {"type": "json_schema", "name": "probe", "schema": schema, "strict": True}}}
        if provider == "ark":
            body["store"] = False
        req = urllib.request.Request(base + "/responses", json.dumps(body).encode(),
            {"Authorization": "Bearer " + os.environ[provider.upper() + "_API_KEY"], "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=900) as response:
                payload = json.load(response)
            chunks = [c.get("text", "") for item in payload.get("output", []) if item.get("type") == "message"
                      for c in item.get("content", []) if c.get("type") in ("output_text", "text")]
            parsed = json.loads("".join(chunks) or payload.get("output_text", ""))
            if parsed != {"ok": True}:
                raise ValueError("preflight JSON did not match")
            checks.append({"role": role, "provider": provider, "requested_model": model,
                           "effort": effort, "status": "passed", "usage": payload.get("usage")})
        except BaseException as error:
            checks.append({"role": role, "provider": provider, "requested_model": model,
                           "status": "failed", "error": _redact(str(error))})
            out.write_text(json.dumps({"status": "failed", "checks": checks}, ensure_ascii=False, indent=2))
            raise
        out.write_text(json.dumps({"status": "running", "checks": checks}, ensure_ascii=False, indent=2))
        print("[接口通过]", role, model, flush=True)
    out.write_text(json.dumps({"status": "completed", "checks": checks}, ensure_ascii=False, indent=2))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--case-root", required=True, type=Path)
    p.add_argument("--transport-log", required=True, type=Path)
    p.add_argument("--result", required=True, type=Path)
    p.add_argument("--codex-executable")
    p.add_argument("--preflight", action="store_true")
    p.add_argument("script", nargs="?")
    p.add_argument("args", nargs=argparse.REMAINDER)
    a = p.parse_args()
    from bridge import install, _redact
    a.case_root = a.case_root.resolve()
    a.result.parent.mkdir(parents=True, exist_ok=True)
    os.chdir(a.case_root)
    bridge = install(a.transport_log, executable=a.codex_executable, timeout=900, max_attempts=8, heartbeat=30)
    started = time.time()
    exit_code, detail = 0, None
    try:
        if a.preflight:
            preflight(a.result.parent / "preflight.json")
        else:
            script = (a.case_root / a.script).resolve()
            if not script.is_relative_to(a.case_root) or not script.is_file():
                raise ValueError("script outside selected case")
            sys.argv = [str(script), *a.args]
            sys.path.insert(0, str(script.parent))
            # Match original isolated-script imports; every worker is a new process.
            runpy.run_path(str(script), run_name="__main__")
    except SystemExit as error:
        exit_code = error.code if isinstance(error.code, int) else (1 if error.code else 0)
        if exit_code:
            detail = _redact(str(error))
    except BaseException as error:
        exit_code = 1
        detail = _redact(f"{type(error).__name__}: {error}")
        print("[原生任务停止]", detail, flush=True)
    finally:
        bridge.uninstall()
        result = {"status": "completed" if exit_code == 0 else "failed", "exit_code": exit_code,
                  "seconds": round(time.time() - started, 2), "detail": detail}
        a.result.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
