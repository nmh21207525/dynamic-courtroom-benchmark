"""Exercise Fresh12's real court, scorer and exporter with an isolated synthetic HTTP transport."""
import contextlib
import csv
import functools
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
BENCH = HERE / "benchmark"
MODE = "offline_synthetic"
INTERRUPTED = 86


def load(path):
    return json.loads(path.read_bytes())


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def install_guard():
    roots = {os.path.realpath(sysconfig.get_path(k)) for k in ("stdlib", "platstdlib")}
    runtime = str(HERE)
    devices = {os.path.realpath(s) for s in (os.devnull, "/dev/urandom", "/etc/localtime")}
    denied = []

    @functools.lru_cache(maxsize=8192)
    def permitted(path):
        resolved = os.path.realpath(path)
        return (resolved == runtime or resolved.startswith(runtime + os.sep) or resolved in devices
                or any(resolved == root or resolved.startswith(root + os.sep) for root in roots))

    def audit(event, args):
        if (event.startswith("socket.") or event in {"subprocess.Popen", "os.system", "os.posix_spawn",
                                                     "os.exec", "os.fork", "os.symlink", "os.link"}):
            denied.append(event + (" " + str(args[0]) if event == "subprocess.Popen" else ""))
            raise PermissionError("offline operation forbidden: " + event)
        if event in {"open", "os.listdir", "os.scandir", "os.chdir", "os.mkdir", "os.remove",
                     "os.rmdir", "os.rename", "shutil.copyfile", "shutil.rmtree"}:
            paths = args[:2] if event in {"os.rename", "shutil.copyfile"} else args[:1]
            for path in paths:
                if isinstance(path, (str, bytes, os.PathLike)) and not permitted(os.fsdecode(path)):
                    denied.append(event)
                    raise PermissionError("offline path outside temporary installation: " + os.fsdecode(path))
    sys.addaudithook(audit)
    return denied


def screen():
    from engine.case_service_v1.access import Access, AccessRejected
    from engine.registry import resolve_case
    from engine.world import World
    from risk_gate import DispatchBlocked, assert_dispatch_allowed
    catalog = load(BENCH / "intake_catalog.json")
    manifest = load(BENCH / "screening/manifest.json")
    policy_hash = hashlib.sha256((BENCH / "risk_policy.json").read_bytes()).hexdigest()
    check(policy_hash == manifest["policy_sha256"], "screening policy digest changed")
    denied, accepted, visibility = [], [], {}
    for number, entry in catalog.items():
        row = manifest["cases"][number]
        for provider in ("packy", "ark"):
            try:
                assert_dispatch_allowed(case_id=number, provider=provider, role="lawyer",
                                        instructions="Inspect the record.", input_text="Offline screening check.")
            except DispatchBlocked as error:
                check(row["status"] == error.status == "skipped_risk", "unexpected dispatch rejection")
            else:
                check(row["dispatch_allowed"] and entry["status"] == "approved", "unscreened dispatch")
        if not row["dispatch_allowed"]:
            check(row["score"] is None and row["exclude_from_aggregate"], "excluded score/denominator")
            check(not (BENCH / "cases" / number).exists(), "excluded material in runtime")
            denied.append(number)
            continue
        case = resolve_case(number)
        world = World(case / "world")
        check(world.declared_rounds == entry["rounds"], "round count changed")
        if world.registration.get('native_events'):
            from engine.engine import Engine, RunState
            from engine.journal import Journal
            folder=case/'offline_tests/visibility';folder.mkdir(parents=True,exist_ok=True)
            engine=Engine(world,RunState(folder/'state.json'),Journal(folder/'events.jsonl'),mock=True)
            later=next(n for n in world.docs if n not in engine.state.d['disclosed'])
            try:engine.do_read_document({'target':later})
            except Exception as e:check(getattr(e,'code',None)=='not_disclosed','wrong visibility rejection')
            else:raise RuntimeError('undisclosed native document visible')
            juror=next(r for r in world.roles if r.startswith('R_JUROR'))
            check(all(not engine.fact_available(juror,f,'') for f in world.facts.values() if juror not in f['roles']),'native role ownership leak')
            check(all(not engine.fact_available('R_DEFENSE',f,'') for f in world.facts.values() if f['min_round']>1),'native future round leak')
            visibility[number]={'later_document_rejected':True,'role_ownership_checked':True,'future_round_checked':True}
            accepted.append(number)
            continue
        issuer = object()
        access = Access(case, issuer)
        defense = access.issue_session("R_DEFENSE", issuer)
        view = access.role_view(defense)
        later = next(n for n in access.docs if not access.visible("R_DEFENSE", n))
        try:
            access.dispatch(defense, {"action": "read_document", "target": later})
        except AccessRejected:
            pass
        else:
            raise RuntimeError("undisclosed document visible")
        juror = next(role for role in access.roles if role.startswith("R_JUROR"))
        juror_view = access.role_view(access.issue_session(juror, issuer))
        check("documents" not in juror_view and "fact_ids" not in juror_view, "juror visibility widened")
        check(bool(view["documents"]), "initial defense packet empty")
        visibility[number] = {"later_document_rejected": True, "juror_scope_checked": True}
        accepted.append(number)
    check(sorted(accepted) == ["016", "069", "070"] and len(denied) == 9, "screening coverage mismatch")
    accepted = [n for n in accepted if n in load(BENCH / "execution_scope.json")["cases"]]
    return {"approved": accepted, "skipped_risk": denied, "visibility": visibility}


def attempts(run):
    path = run / "call_attempts.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def hear(number, run_name, action):
    from engine import llm, run as runner
    from engine.journal import Journal
    from engine.registry import resolve_case
    from freeze import verify
    from offline_transport import SyntheticTransport
    from scoring.formal import grade_formal, _verify_proof

    case = resolve_case(number)
    run = case / "runs" / run_name
    profile = load(BENCH / "config.json")["lawyer_profiles"][run_name.split("_")[0]]
    kwargs = dict(candidate=profile["provider"], effort=profile["effort"], mock=False, seed=8,
                  fingerprint=verify()["version"])
    fixture = SyntheticTransport("ordinary")
    def reply(backend, body):
        check(action != "replay", "completed hearing or grade dispatched again")
        return fixture.request(backend, body)

    with patch.object(llm.ResponsesBackend, "_request", reply):
        if action == "interrupt":
            original = runner.commit_checkpoint
            def stop_with_pending_checkpoint(directory):
                step = load(directory / ".step-checkpoint/checkpoint.json")["step"]
                prefix = "step-" + str(step) + "/"
                prior = [r["request_hash"] for r in attempts(run) if r.get("ok") and r["slot"].startswith(prefix)]
                if step >= 1 and prior:
                    save(run / "offline-interruption.json", {"step": step, "successful_in_step": prior,
                         "attempts": len(attempts(run)), "synthetic_calls": len(fixture.bodies)})
                    os._exit(INTERRUPTED)
                original(directory)
            with patch.object(runner, "commit_checkpoint", stop_with_pending_checkpoint):
                runner.run_one(case, run, **kwargs)
            raise RuntimeError("offline interruption was not reached")
        summary = runner.run_one(case, run, **kwargs)
        grade = grade_formal(case, run, mock=False, score_mode="combined_rubric")

    state = load(run / "state.json")
    journal = Journal(run / "author_events.jsonl")
    ids = {e["event_id"] for e in journal.entries}
    check(journal.verify() and ids and state["stage"] == "done", "incomplete journal")
    check(summary["status"] == "completed" and summary["procedure_completion"]["complete"], "incomplete trial")
    check(state["round"] == load(case/"world/manifest.json")["simulation_round_count"] and grade["status"] == "completed", "missing round or grade")
    check(load(run / "jury_record.json")["status"] == "complete", "missing jury export")
    check(set(grade["graders"]) == {"gpt", "seed"}, "both graders required")
    proofs = {}
    for name, total in grade["graders"].items():
        report = load(run / "formal_scores" / ("grader_" + name + ".json"))
        for proof in report["receipts"]:
            _verify_proof(run, proof)
        check(report["receipts"] and total["subjective_items"], "missing grader evidence")
        check(all(item["evidence"] and set(item["evidence"]) <= ids for item in total["subjective_items"]),
              "invalid transcript citation")
        proofs[name] = len(report["receipts"])
    check(grade["graders"]["gpt"]["objective_items"] == grade["graders"]["seed"]["objective_items"],
          "deterministic items differ")
    restored = None
    if run_name == "gpt_r1":
        checkpoint = load(run / "offline-interruption.json")
        recovered = [load(p)["restored_step"] for p in (run / "interrupted_steps").glob("*/recovery.json")]
        check(checkpoint["step"] in recovered, "checkpoint did not survive restart")
        prior = set(checkpoint["successful_in_step"])
        after = attempts(run)[checkpoint["attempts"]:]
        check(not any(r.get("request_hash") in prior for r in after), "accepted request repeated after restart")
        check(all((run / "call_cache" / (h + ".json")).is_file() for h in prior), "accepted cache missing")
        restored = {"restored_step": checkpoint["step"], "cached_in_step": len(prior), "redispatches": 0}
    return {"case_id": number, "run": run_name, "status": summary["status"], "rounds": state["round"],
            "events": len(ids), "grader_receipts": proofs, "checkpoint": restored,
            "synthetic_calls_in_process": len(fixture.bodies)}


def export(number):
    from deliver import package_case, verify_archive, verify_formal_case
    from engine.registry import resolve_case
    from freeze import verify
    from scoring.formal import build_four_scores

    case = resolve_case(number)
    version = verify()["version"]
    matrix = build_four_scores(case)
    check(verify_formal_case(case, version) == matrix, "score matrix identity mismatch")
    record = package_case(number, mock=False, conclusion={"status": "completed"})
    check(verify_archive(Path(record["archive"]))["formal_score_combinations_completed"] == 4,
          "archive missing a lawyer/grader combination")
    path = case / "formal_scores/four-scores.csv"
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    check(len(rows) == 4 and len(matrix["scores"]) == 4, "CSV/JSON score count mismatch")
    for row, expected in zip(rows, matrix["scores"]):
        check(all(row[key] == str(expected[key]) for key in row), "CSV/JSON scores differ")
    return {"case_id": number, "verified_result_zip_sha256": record["archive_sha256"],
            "matrix_sha256": matrix["matrix_sha256"], "scores": rows}


def worker(action, number, run_name):
    check((HERE / "OFFLINE_SYNTHETIC").read_text(encoding="ascii") == MODE,
          "offline workers require an isolated test copy")
    # Python 3.8 initializes uuid via the system uname utility on macOS.
    import uuid
    denied = install_guard()
    sys.path[:0] = [str(BENCH), str(BENCH / "tests")]
    os.environ.update(COURT_CASE_ID=number, COURT_RUNTIME_STATE=str(BENCH / "runtime_state"))
    from offline_transport import offline_environment
    offline_environment()
    with contextlib.redirect_stdout(io.StringIO()):
        if action == "screen":
            result = screen()
        elif action == "export":
            result = export(number)
        else:
            result = hear(number, run_name, action)
    check(not denied, "offline isolation violation: " + ", ".join(denied))
    print(json.dumps(result, ensure_ascii=False))


def run_offline(frozen):
    results = HERE / "offline-results"
    results.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".scratch-", dir=str(results)) as temp:
        scratch = Path(temp)
        (scratch / "OFFLINE_SYNTHETIC").write_text(MODE, encoding="ascii")
        shutil.copyfile(__file__, scratch / "offline_acceptance.py")
        for name in list(frozen["files"]) + ["freeze/manifest.json"]:
            target = scratch / "benchmark" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(BENCH / name, target)
        def invoke(action, number="069", run_name="gpt_r1"):
            command = [sys.executable, "-I", "-S", "-B", "-X", "utf8", str(scratch / "offline_acceptance.py"),
                       action, number, run_name]
            env = {"PATH": os.defpath, "TMPDIR": str(scratch), "LC_ALL": "C"}
            result = subprocess.run(command, cwd=str(scratch), env=env, text=True, encoding="utf-8",
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            expected = INTERRUPTED if action == "interrupt" else 0
            if result.returncode != expected:
                raise RuntimeError(f"{number}/{run_name} {action} exited {result.returncode}\n" + result.stderr)
            return None if action == "interrupt" else json.loads(result.stdout)
        screening = invoke("screen")
        hearings, exports, repeated = [], [], []
        for number in screening["approved"]:
            for run_name in ("gpt_r1", "seed_r1"):
                if run_name == "gpt_r1":
                    invoke("interrupt", number, run_name)
                hearings.append(invoke("hear", number, run_name))
                replay = invoke("replay", number, run_name)
                repeated.append(replay["synthetic_calls_in_process"])
            exports.append(invoke("export", number))
            print(f"{number}  两场原定轮数庭审完成，双评分、导出及重复启动已验证。", flush=True)
        check(len(hearings) == 2 * len(screening["approved"]) and repeated == [0] * len(hearings), "incomplete offline acceptance")
        score_rows = [{"mode": MODE, "case_id": record["case_id"], **row}
                      for record in exports for row in record["scores"]]
        report = {"mode": MODE, "result": "passed", "freeze_version": frozen["version"], "external_model_calls": 0,
                  "isolation": "fresh frozen copy; isolated Python; socket/process/file audit guards",
                  "screening": screening, "hearings": hearings, "exports": exports,
                  "completed_run_replay_dispatches": repeated}
        folder = Path(tempfile.mkdtemp(prefix="verified-", dir=str(results)))
        with (folder / "offline-four-scores.csv").open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(score_rows[0]))
            writer.writeheader()
            writer.writerows(score_rows)
        save(folder / "offline-verification.json", report)
    print("离线验收通过（合成应答，外部模型调用 0）。报告目录", folder)


if __name__ == "__main__":
    worker(*sys.argv[1:])
