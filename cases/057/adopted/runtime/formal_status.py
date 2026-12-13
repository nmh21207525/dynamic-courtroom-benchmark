"""Read a snapshot of this frozen experiment's hearing and grading workers."""
import datetime
import fcntl
import json
import re
from pathlib import Path

from run_batch import CASE_IDS, RUNS
from scoring.formal import GRADERS, FormalScoringError, _verify_proof, digest


def read(path):
    try:
        with path.open(encoding="utf-8") as stream:
            return json.load(stream)
    except FileNotFoundError:
        return {}


def rows(path):
    if path.is_file():
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if line.endswith("\n") and line.strip():
                    yield json.loads(line)


def attempt_key(row, prefix):
    physical = row.get("physical_request_hash", "")
    logical = row.get("request_hash", "")
    attempt = row.get("attempt")
    if (not row.get("slot", "").startswith(prefix) or type(attempt) is not int or attempt < 1
            or not re.fullmatch("[a-f0-9]{64}", logical) or not re.fullmatch("[a-f0-9]{64}", physical)):
        return None
    return logical, physical, attempt


def verify_receipt(saved, path, prefix):
    record = saved.get("record", {})
    key = attempt_key(record, prefix)
    response = saved.get("response", {})
    usage = response.get("usage", {})
    if (key and saved.get("request_hash") == record.get("request_hash") == path.stem
            and record.get("ok") is True and isinstance(response.get("raw_id"), str) and response["raw_id"].strip()
            and isinstance(response.get("text"), str) and response["text"].strip()
            and response.get("model_identity", {}).get("match") in {"exact", "known_provider_alias"}
            and response["model_identity"].get("requested_model") == record.get("model")
            and response["model_identity"].get("reported_model") == record.get("reported_model")
            and all(type(usage.get(field)) is int and usage[field] >= 0 and usage[field] == record.get(field)
                    for field in ("input_tokens", "output_tokens", "total_tokens"))):
        return key
    return None


def counts(run, prefix):
    finished, successful = set(), set()
    for name in ("call_attempts.jsonl", "usage_ledger.jsonl", "quality_usage_ledger.jsonl"):
        for row in rows(run / name):
            key = attempt_key(row, prefix)
            if key and type(row.get("ok")) is bool:
                finished.add(key)
    for path in (run / "call_cache").glob("*.json"):
        key = verify_receipt(read(path), path, prefix)
        if key:
            successful.add(key)
    finished.update(successful)
    pending = attempt_key(read(run / "inflight_request.json"), prefix)
    unknown = attempt_key(read(run / "unknown_dispatch.json"), prefix)
    identifiable = finished | {key for key in (pending, unknown) if key}
    return {"request_attempts":len(identifiable), "finished_attempts":len(finished),
            "successful_receipts":len(successful), "inflight":int(bool(pending and pending not in finished)),
            "delivery_unknown":int(bool(unknown and unknown not in successful))}


def completed_scores(run, identity, prefix):
    folder = run / "formal_scores"
    summary = read(folder / "summary.json")
    binding = read(folder / "binding.json")
    if (not identity or summary.get("mock") is not False or summary.get("run") != run.name
            or summary.get("binding_sha256") != digest(binding)
            or binding.get("run_config_sha256") != digest(identity)):
        return 0
    completed = 0
    for grader, provider in GRADERS.items():
        total = summary.get("graders", {}).get(grader, {})
        grade = read(folder / ("grader_" + grader + ".json"))
        if (total.get("status") != "completed" or type(total.get("percent")) not in (int, float)
                or grade.get("status") != "completed" or grade.get("mock") is not False
                or grade.get("binding_sha256") != summary["binding_sha256"]
                or grade.get("provider") != provider or not grade.get("receipts")):
            continue
        try:
            for proof in grade["receipts"]:
                if proof.get("provider") != provider or not proof.get("slot", "").startswith(prefix + "formal-score-" + grader + "-"):
                    raise FormalScoringError("grader_receipt_outside_run")
                _verify_proof(run, proof)
        except (OSError, ValueError, KeyError, TypeError, FormalScoringError):
            continue
        completed += 1
    return completed


def live_worker(root, worker, stem, case_id, run_name, version):
    pid = worker.get("pid")
    if (type(pid) is not int or pid <= 0 or not worker.get("process_identity") or worker.get("mock") is not False
            or (worker.get("case_id"), worker.get("run_name"), worker.get("freeze_version")) != (case_id, run_name, version)):
        return False
    try:
        with stem.with_suffix(".lock").open("rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                proc = Path("/proc", str(pid))
                stat = (proc / "stat").read_text().rsplit(")", 1)[1].split()
                return (stat[0] != "Z" and stat[19] == worker["process_identity"]
                        and (proc / "cwd").resolve(strict=True) == root)
    except (FileNotFoundError, ProcessLookupError, PermissionError, IndexError):
        pass
    return False


def report(root):
    root = root.resolve()
    runtime = root / "runtime_state"
    version = read(root / "freeze/manifest.json")["version"]
    experiment = read(root / "config.json")["batch_id"]
    batch = read(runtime / "batch.json")
    if batch and (batch.get("mock") is not False or batch.get("freeze_version") != version):
        raise ValueError("batch_identity_mismatch")
    binding = read(runtime / "service_binding.json")
    local_binding = read(runtime / "local_service_binding.json")
    local_checks = local_binding.get("service_checks", [])
    screening = read(root / "screening/manifest.json").get("cases", {})
    result = {"utc":datetime.datetime.now(datetime.timezone.utc).isoformat(), "experiment_id":experiment,
              "freeze_version":version, "service_checks":{
                  "referenced_http_200_receipts":sum(row.get("http_status") == 200 for row in binding.get("service_checks", [])),
                  "fresh8_service_requests":local_binding.get("fresh8_service_requests", 0),
                  "fresh8_successful_receipts":sum(row.get("status") == "available" and row.get("http_status") == 200
                      and re.fullmatch("[a-f0-9]{64}", row.get("receipt_id_sha256", "")) is not None for row in local_checks),
                  "fresh8_dispatch_pending":sum(row.get("status") == "dispatch_pending" for row in local_checks),
                  "fresh8_stopped":sum(row.get("status") == "stopped" for row in local_checks)}, "cases":{}}
    for case_id in CASE_IDS:
        state = batch.get("cases", {}).get(case_id, {})
        risk = screening.get(case_id, {})
        initial = "skipped_risk" if risk.get("status") == "skipped_risk" else "not_started"
        case = {"status":state.get("status", initial), "reason":state.get("reason", risk.get("reason") if initial == "skipped_risk" else None), "runs":{}}
        for name in RUNS:
            run = root / "cases" / case_id / "runs" / name
            stem = runtime / "workers/formal" / (case_id + "-" + name)
            worker = read(stem.with_suffix(".json"))
            identity = read(run / "run_config.json")
            if identity and (identity.get("mock") is not False or identity.get("content_fingerprint") != version
                             or identity.get("experiment_id") != experiment or identity.get("run") != name
                             or identity.get("case") != case_id):
                raise ValueError("run_identity_mismatch_" + case_id + "_" + name)
            prefix = "/".join((experiment, version, case_id, name, ""))
            metrics = counts(run, prefix)
            if not identity and metrics["request_attempts"]:
                raise ValueError("requests_lack_run_identity_" + case_id + "_" + name)
            scores = completed_scores(run, identity, prefix)
            progress = read(run / "progress.json") if identity else {}
            active = live_worker(root, worker, stem, case_id, name, version)
            task = state.get("tasks", {}).get(name, {})
            case["runs"][name] = {**metrics, "active_worker":active, "pid":worker.get("pid") if active else None,
                                 "phase":worker.get("phase", task.get("status", initial)), "stage":progress.get("stage"),
                                 "completed_steps":progress.get("completed_steps", 0),
                                 "scores":scores, "log":str(stem.with_suffix(".log").relative_to(root))}
        for field in ("request_attempts", "finished_attempts", "successful_receipts", "inflight", "delivery_unknown", "scores"):
            case[field] = sum(run[field] for run in case["runs"].values())
        case["active_hearings"] = sum(run["active_worker"] and run["phase"] == "court" for run in case["runs"].values())
        result["cases"][case_id] = case
    return result


if __name__ == "__main__":
    print(json.dumps(report(Path(__file__).resolve().parent), ensure_ascii=False))
