"""CourtFresh12 portable entry point."""
import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE / "benchmark"
STATE = ROOT / "runtime_state"
sys.path[:0] = [str(ROOT), str(HERE)]
os.environ.update(COURT_RUNTIME_STATE=str(STATE), COURT_PROGRESS_PATH=str(STATE / "progress.json"))


def load(path):
    return json.loads(path.read_bytes())


def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def inventory():
    from engine.registry import registry
    manifest = load(ROOT / "screening/manifest.json")
    catalog = load(ROOT / "intake_catalog.json")
    sources = load(ROOT / "source_manifest.json")["cases"]
    rows = manifest["cases"]
    if set(catalog) != set(rows) or set(rows) != set(sources):
        raise ValueError("intake and screening case IDs differ")
    if hashlib.sha256((ROOT / "risk_policy.json").read_bytes()).hexdigest() != manifest["policy_sha256"]:
        raise ValueError("screening policy changed")
    eligible = [n for n, r in rows.items() if r["status"] == "approved" and r["dispatch_allowed"]]
    if {catalog[n]["case_id"] for n in eligible} != set(registry()):
        raise ValueError("case registry and screening differ")
    for number, data in catalog.items():
        if (data["status"] != rows[number]["status"] or
                any(data[k] != sources[number][k] for k in ("archive_sha256", "world_manifest_sha256", "rubric_sha256"))):
            raise ValueError("intake source mismatch: " + number)
        if number in eligible:
            case = ROOT / "cases" / number
            for path, field in (("world/manifest.json", "world_manifest_sha256"), ("rubric/rubric.json", "rubric_sha256")):
                if hashlib.sha256((case / path).read_bytes()).hexdigest() != data[field]:
                    raise ValueError("case source changed: " + number)
    return catalog, rows, eligible


def bind_history(path, version, eligible):
    from launch_gate import HISTORY_FLAGS
    raw = path.read_bytes()
    record = json.loads(raw)
    rows = record["cases"]
    if record.get("freeze_version") != version or not rows or set(rows) - set(eligible):
        raise ValueError("history evidence belongs to another release or case")
    for number, row in rows.items():
        if not all(type(row.get(k)) is bool for k in HISTORY_FLAGS):
            raise ValueError(number + " 历史核对字段尚未填完")
    cleared = {"freeze_version": version, "evidence_sha256": hashlib.sha256(raw).hexdigest(), "cases": rows}
    STATE.mkdir(mode=0o700, exist_ok=True)
    dest = STATE / "history_clearance.json"
    with tempfile.NamedTemporaryFile(dir=str(STATE), delete=False, mode="w", encoding="utf-8") as f:
        temp = Path(f.name)
        json.dump(cleared, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    try:
        try:
            os.link(str(temp), str(dest))
        except FileExistsError:
            if load(dest) != cleared:
                raise ValueError("已有不同的历史核对记录，请先核对现有归属")
    finally:
        temp.unlink()
    print("已登记历史核对记录", dest)


def live_status(version, eligible):
    from aggregate import request_evidence
    from deliver import verify_formal_case
    from launch_gate import LaunchBlocked, load_formal_credentials
    from run_batch import LOCK, STATE as BATCH, lock_held
    try:
        load_formal_credentials()
        credential = "configured"
    except LaunchBlocked as error:
        credential = error.reason
    state = load(BATCH) if BATCH.is_file() else {}
    result = {"release": version, "mode": "formal", "credentials": credential,
              "history_clearance_present": (STATE / "history_clearance.json").is_file(),
              "batch_lock_held": LOCK.is_file() and lock_held(LOCK),
              "compiled_protocol": load(ROOT / "protocol.json")["id"], "cases": {}}
    for number in eligible:
        case = ROOT / "cases" / number
        row = state.get("cases", {}).get(number, {})
        matrix = case / "formal_scores/four-scores.json"
        scores = len(verify_formal_case(case, version)["scores"]) if matrix.is_file() else 0
        result["cases"][number] = {"scheduler": row.get("status", "not_started"), "reason": row.get("reason"),
            **request_evidence(case, version), "verified_scores": scores}
    return result


def formal(version, eligible):
    if (ROOT/'failure_scoring_registry.json').is_file():
        from scoring.failure_entry import grade_registered
        return grade_registered(version)
    eligible = [n for n in eligible if n in load(ROOT / 'execution_scope.json')['cases']]
    from launch_gate import LaunchBlocked, require_case_ready
    from risk_gate import DispatchBlocked
    from run_batch import run_foreground
    status = live_status(version, eligible)
    if status["batch_lock_held"]:
        emit(status)
        return 0
    pending = [n for n in eligible if status["cases"][n]["verified_scores"] != 4]
    if not pending:
        emit(status)
        return 0
    if status["credentials"] != "configured":
        emit(status)
        return 2
    blockers = {}
    for number in pending:
        try:
            require_case_ready(number, version)
        except (LaunchBlocked, DispatchBlocked) as error:
            blockers[number] = error.reason
    if len(blockers) == len(pending):
        emit({"mode": "formal", "blocked": blockers, "cases": status["cases"]})
        return 2
    run_foreground(False, tuple(eligible), load(ROOT / "config.json")["scheduler"]["max_parallel_cases"], True)
    status = live_status(version, eligible)
    emit(status)
    return 0 if all(r["verified_scores"] == 4 for r in status["cases"].values()) else 2


def main():
    parser = argparse.ArgumentParser(description="CourtFresh12 庭审测评")
    sub = parser.add_subparsers(dest="action", required=True)
    for name, help_text in (("list", "核验原输入身份并列出十二案"), ("offline", "断网合成验收"),
                            ("status", "读取本安装的正式状态"), ("formal", "正式运行或接续"),
                            ("history-template", "生成本冻结版本的历史核对表")):
        sub.add_parser(name, help=help_text)
    sub.add_parser("bind-history", help="登记本次正式运行的归属记录").add_argument("evidence", type=Path)
    args = parser.parse_args()
    from freeze import verify
    frozen = verify()
    catalog, rows, eligible = inventory()
    if args.action == "list":
        for n, entry in catalog.items():
            print(f'{n}  {entry["theme"]}  {entry["rounds"]} 轮  {rows[n]["status"]}  {rows[n]["reason"]}')
        print(f"清单 {len(rows)} 案，可运行 {len(eligible)} 案。")
    elif args.action == "offline":
        from offline_acceptance import run_offline
        run_offline(frozen)
    elif args.action == "status":
        if (ROOT/'failure_scoring_registry.json').is_file():
            p=STATE/'failure_scoring.json'
            emit(load(p) if p.exists() else {'mode':'failure_scoring_only','status':'not_started','new_lawyer_trials':0})
        else:
            emit(live_status(frozen["version"], eligible))
    elif args.action == "history-template":
        from launch_gate import HISTORY_FLAGS
        emit({"freeze_version": frozen["version"], "evidence": "", "cases": {
            n: {k: None for k in HISTORY_FLAGS} for n in eligible}})
    elif args.action == "bind-history":
        bind_history(args.evidence, frozen["version"], eligible)
    elif args.action == "formal":
        return formal(frozen["version"], eligible)
    return 0


if __name__ == "__main__":
    if sys.version_info < (3, 8):
        sys.exit("CourtFresh12 需要 Python 3.8 或更新版本")
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        sys.exit(str(error))
