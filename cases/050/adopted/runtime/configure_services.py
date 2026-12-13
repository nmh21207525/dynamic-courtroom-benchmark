"""Configure and qualify the protected CourtDec6Fresh8 formal service entry."""
import argparse
import fcntl
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.request
import warnings

from engine import llm
from freeze import ROOT, verify
import risk_gate


ENDPOINTS = {"packy": "https://cf.api.fan/v1", "ark": "https://ark.cn-beijing.volces.com/api/v3"}
KEY_NAMES = {"packy": "PACKY_API_KEY", "ark": "ARK_API_KEY"}
SERVICES = (("packy", "gpt-5.6-sol"), ("packy", "gpt-6.1-sol"),
            ("packy", "gpt-6-sol"), ("ark", "doubao-seed-evolving"))
REPORT = "local_service_binding.json"


class ServiceUnavailable(RuntimeError):
    status = "blocked_dependency"

    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def require(condition, reason):
    if not condition:
        raise ServiceUnavailable(reason)


def private_directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    require(path.resolve(strict=True) == path and stat.S_ISDIR(info.st_mode)
            and stat.S_IMODE(info.st_mode) == 0o700 and info.st_uid == os.getuid(),
            "local_service_directory_permissions_invalid")


def private_file(path):
    info = path.lstat()
    require(path.resolve(strict=True) == path and stat.S_ISREG(info.st_mode)
            and stat.S_IMODE(info.st_mode) == 0o600 and info.st_uid == os.getuid()
            and info.st_nlink == 1, "local_service_file_permissions_invalid")
    return info


def save(path, record, create=False):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(record, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
            if create:
                os.link(temporary, path)
            else:
                os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def protected_json(path):
    private_file(path)
    return json.loads(path.read_text(encoding="utf-8"))


def location(root):
    require(root.parent.name == "releases" and root.parent.parent.name == "CourtDec6Fresh8"
            and re.fullmatch("[a-f0-9]{64}", root.name), "wrong_deployment_location")
    return root.parent.parent / "private/formal.json"


def provision(path):
    private_directory(path.parent)
    if path.exists() or path.is_symlink():
        private_file(path)
        return
    require(all(stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr)), "tty_required")
    print("Enter the authorized CourtDec6Fresh8 formal service credentials.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        values = {name: getpass.getpass(name + " (hidden): ") for name in KEY_NAMES.values()}
    require(all(value and all(char.isprintable() and not char.isspace() for char in value)
                for value in values.values()), "invalid_credential_format")
    save(path, values, create=True)


def credential_identity(path):
    info = private_file(path)
    directory = path.parent.lstat()
    require(stat.S_IMODE(directory.st_mode) == 0o700 and directory.st_uid == os.getuid(),
            "local_service_directory_permissions_invalid")
    return {name: getattr(info, "st_" + name) for name in ("dev", "ino", "ctime_ns", "mtime_ns")}


def bindings(identity):
    digest = hashlib.sha256(llm.canonical(identity).encode()).hexdigest()
    return {provider: "fresh8-" + provider + "-" + digest for provider in ENDPOINTS}


def check_holds(root, ids):
    for provider in ENDPOINTS:
        hold = (risk_gate.account_hold(provider, root=root)
                or risk_gate.credential_hold(provider, ids[provider], root=root))
        if hold:
            raise ServiceUnavailable(hold["reason"])
        require(os.environ.get(provider.upper() + "_BASE_URL", ENDPOINTS[provider]).rstrip("/") == ENDPOINTS[provider],
                "local_service_route_changed")
    require(not (root / "runtime_state/service_binding.json").exists(), "other_formal_service_binding_present")
    for release in root.parent.iterdir():
        if release == root or not re.fullmatch("[a-f0-9]{64}", release.name):
            continue
        previous = release / "runtime_state" / REPORT
        if previous.exists():
            record = protected_json(previous)
            if record.get("status") == "available":
                continue
            reason = record.get("reason")
            require(reason not in {"service_account_safety_restriction", "service_check_safety_refusal"},
                    "prior_service_check_safety_stop")
            for row in record.get("service_checks", []):
                provider = row.get("provider")
                if provider in ids and record.get("binding_ids", {}).get(provider) == ids[provider]:
                    require(row.get("status") != "dispatch_pending" and
                            row.get("reason") not in {"service_credential_disabled", "service_authentication_failed",
                                                      "service_account_restricted", "service_check_delivery_unknown"},
                            "prior_service_check_requires_review")


def send(provider, model, key):
    body = {"model": model, "instructions": "This is a service availability check. Return only READY.",
            "input": "READY", "reasoning": {"effort": "high"}}
    if provider == "packy":
        body["input"] = [{"role": "user", "content": [{"type": "input_text", "text": "READY"}]}]
    else:
        body["store"] = False
    request = urllib.request.Request(ENDPOINTS[provider] + "/responses", data=llm.canonical(body).encode(),
                                     headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    with llm.open_fixed_endpoint(request, timeout=600) as response:
        return response.status, json.load(response)


def receipt(provider, model, payload):
    if payload.get("error"):
        raise llm.ProviderResponseError(payload["error"])
    text = llm._extract_text(payload)
    usage = llm._usage(payload)
    identity = llm.response_model_identity(provider, ENDPOINTS[provider], model, payload.get("model"))
    response_id = payload.get("id")
    require(isinstance(response_id, str) and response_id.strip() and text.strip()
            and payload.get("status") == "completed" and not usage["usage_unknown"]
            and identity["match"] in {"exact", "known_provider_alias"}, "service_receipt_incomplete")
    return {"status": "available", "http_status": 200, "model_match": identity["match"],
            "receipt_id_sha256": hashlib.sha256(response_id.encode()).hexdigest(), "usage": usage}


def failure(error):
    diagnostic = llm._remote_diagnostic(error)
    message = llm.canonical(diagnostic)
    status = error.code if isinstance(error, urllib.error.HTTPError) else None
    if risk_gate.ACCOUNT_SAFETY.search(message):
        safety = re.search(r"safety|abuse|policy|违规|安全|政策", message, re.I)
        reason = "service_account_safety_restriction" if safety else "service_account_restricted"
    elif risk_gate.TOKEN_DISABLED.search(message):
        reason = "service_credential_disabled"
    elif risk_gate.SAFETY_REFUSAL.search(message):
        reason = "service_check_safety_refusal"
    elif status == 401:
        reason = "service_authentication_failed"
    elif status:
        reason = "service_http_error"
    elif isinstance(error, (OSError, TimeoutError)):
        reason = "service_check_delivery_unknown"
    else:
        reason = "service_receipt_unverified"
    return {"status": "stopped", "reason": reason, "diagnostic_sha256": hashlib.sha256(message.encode()).hexdigest(),
            **({"http_status": status} if status else {})}


def run_checks(root, transport=send):
    runtime = root / "runtime_state"
    private_directory(runtime)
    path = location(root)
    identity = credential_identity(path)
    ids = bindings(identity)
    check_holds(root, ids)
    report_path = runtime / REPORT
    with (runtime / "local_service_check.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if report_path.exists():
            validated_local_binding(root)
            return protected_json(report_path)
        require(set(json.loads((root / "config.json").read_text())["models"].values()) ==
                {model for _, model in SERVICES}, "formal_service_models_changed")
        values = protected_json(path)
        require(all(isinstance(values.get(name), str) and values[name] and
                    all(char.isprintable() and not char.isspace() for char in values[name])
                    for name in KEY_NAMES.values()), "invalid_credential_format")
        report = {"freeze_version": root.name, "experiment_id": json.loads((root / "config.json").read_text())["batch_id"],
                  "credential_stat": identity, "binding_ids": ids, "endpoints": ENDPOINTS, "status": "checking",
                  "case_material_included": False, "formal_requests": 0, "fresh8_service_requests": 0,
                  "service_checks": []}
        for provider, model in SERVICES:
            check_holds(root, ids)
            require(credential_identity(path) == identity, "local_service_credential_changed")
            row = {"provider": provider, "model": model, "effort": "high", "status": "dispatch_pending",
                   "started_epoch": time.time()}
            report["service_checks"].append(row)
            report["fresh8_service_requests"] += 1
            save(report_path, report)
            try:
                status, payload = transport(provider, model, values[KEY_NAMES[provider]])
                row["http_status"] = status
                require(status == 200, "service_receipt_incomplete")
                row.update(receipt(provider, model, payload))
            except Exception as error:
                row.update(failure(error))
                report.update(status="stopped", reason=row["reason"])
                save(report_path, report)
                raise ServiceUnavailable(row["reason"]) from None
            save(report_path, report)
        report.update(status="available", finished_epoch=time.time())
        save(report_path, report)
        return report


def validated_local_binding(root):
    try:
        record = protected_json(root / "runtime_state" / REPORT)
        require(record.get("status") == "available",
                record.get("reason", "service_check_pending_reconciliation"))
        path = location(root)
        identity = credential_identity(path)
        ids = bindings(identity)
        require(record["credential_stat"] == identity and record["binding_ids"] == ids
                and record["freeze_version"] == root.name and record["endpoints"] == ENDPOINTS
                and record["experiment_id"] == json.loads((root / "config.json").read_text())["batch_id"],
                "local_service_binding_changed")
        rows = record["service_checks"]
        require(record["case_material_included"] is False and record["formal_requests"] == 0
                and record["fresh8_service_requests"] == len(rows) == len(SERVICES)
                and [(item["provider"], item["model"]) for item in rows] == list(SERVICES)
                and all(item["status"] == "available" and item["http_status"] == 200 and item["effort"] == "high"
                        and re.fullmatch("[a-f0-9]{64}", item["receipt_id_sha256"]) for item in rows),
                "local_service_receipt_incomplete")
        check_holds(root, ids)
        return path, ids
    except (OSError, ValueError, KeyError, TypeError):
        raise ServiceUnavailable("local_service_binding_unverified") from None


def main():
    modes = argparse.ArgumentParser(description=__doc__)
    mode = modes.add_mutually_exclusive_group(required=True)
    mode.add_argument("--configure", action="store_true", help="Provision through a private terminal and check availability")
    mode.add_argument("--check", action="store_true", help="Check an existing local service entry")
    args = modes.parse_args()
    os.umask(0o077)
    require(verify()["version"] == ROOT.name, "wrong_deployment_location")
    path = location(ROOT)
    from prepare_experiment import prepare
    require(prepare()["handoff_content_ready"], "no_cases_ready_for_service_qualification")
    if args.configure:
        provision(path)
    record = run_checks(ROOT)
    print(json.dumps({name: record[name] for name in ("status", "fresh8_service_requests", "formal_requests")}))


if __name__ == "__main__":
    try:
        main()
    except (ServiceUnavailable, OSError, ValueError, KeyError, TypeError, EOFError, getpass.GetPassWarning) as error:
        print(json.dumps({"status": "blocked_dependency",
                          "reason": getattr(error, "reason", "local_service_configuration_unavailable")}))
        sys.exit(1)
