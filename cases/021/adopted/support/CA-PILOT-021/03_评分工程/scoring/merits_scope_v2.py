"""Strict-three session: inherit the case's original merits rubric on its actual opportunities.
Never turn a post-disposition record-review action into an earlier evidentiary action.
"""
import hashlib
import json
import re
from pathlib import Path

PROTOCOL = "strict-three-session-v2"
SCORE_PROTOCOL = "strict-three-session-native-scoring-v2"
SCOPE = "merits-through-effective-outcome-v2"

def require(value, why):
    if not value:
        raise ValueError("V2 scoring scope: " + why)

def verify_artifacts(run, rows):
    """Source journal is authoritative for each version and its final alias.
    Native file export is UTF-8; compare exact bytes (including CSV line endings)."""
    expected = {}
    counts = {}
    for row in rows:
        if row.get("kind") != "artifact":
            continue
        meta = row["meta"]
        name, version = meta["filename"], meta["version"]
        require(isinstance(name,str) and re.fullmatch(r"[A-Za-z0-9_.-]+", name) and name not in {".",".."}, "invalid work-product name")
        counts[name] = counts.get(name,0)+1
        require(type(version) is int and version==counts[name],"invalid work-product version")
        h = hashlib.sha256(row["text"].encode("utf-8")).hexdigest()
        expected[name] = expected[f"versions/{name}.{version:03d}.txt"] = h
    folder = Path(run)/"artifacts"
    require(not folder.is_symlink(), "invalid artifacts directory")
    actual = {}
    for p in folder.rglob("*"):
        require(not p.is_symlink(),"symlink in work products")
        if p.is_file():
            actual[p.relative_to(folder).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    require(actual == expected, "work products differ from the executed merits prefix")
    return hashlib.sha256(json.dumps(expected, sort_keys=True, separators=(",",":")).encode()).hexdigest()

def project_merits(raw_state, rows, completion, run):
    """Called only after the full schedule is independently verified against actual events.
    The source court_state remains the immutable merits state. New session records use
    the outer journal only. Native handlers therefore continue seeing their true NA inputs."""
    require(completion.get("protocol")==PROTOCOL and completion.get("complete") is True,"not a completed strict-three session")
    ids = completion["expected_stages"]
    require(len(ids)==16 and len(set(ids))==16 and completion["completed_stages"]==ids and completion["visited_rounds"]==[1,2,3],
            "incomplete stage schedule")
    order = [idx for idx,e in enumerate(rows) if e["kind"]=="verdict"]
    require(len(order)==1 and rows[-1]["kind"]=="experiment_completed","expected one effective verdict and a final experiment completion")
    i = order[0]
    verdict = rows[i]
    prefix = rows[:i+1]
    stage = verdict["stage_id"]
    stages = [e["stage_id"] for e in prefix if e["kind"]=="stage_entered"]
    require(stage in ids and stages == ids[:ids.index(stage)+1], "native merits stages not a contiguous prefix")
    require(not any(e["kind"].startswith("post_disposition") for e in prefix), "record-review used before disposition")
    native = raw_state["case_extension"]["court_state"]
    source_stages = [e["data"]["stage_id"] for e in native["events"] if e["kind"]=="stage_entered"]
    require(source_stages==stages, "procedural sessions cannot create native merits opportunities")
    posts = completion.get("post_disposition_stages", [])
    require(posts==ids[len(stages):],"review/merits stage partition differs")
    cutoff = completion.get("merits_cutoff")
    if len(stages) < len(ids):
        require(isinstance(cutoff,dict) and cutoff.get("stage_id")==stage and
                cutoff.get("verdict_event_id")==verdict["event_id"] and cutoff.get("verdict_event_hash")==verdict["hash"],
                "unbound early-merits record")
        require(sum(e["kind"]=="court_terminated" for e in prefix)==1,"missing/duplicate merits court order")
    if cutoff:
        require(isinstance(cutoff,dict) and cutoff.get("stage_id")==stage, "invalid merits cutoff")
    artifact_sha=verify_artifacts(run, prefix)
    # Do not mutate the full state used to prove all 16 stages. Every remaining
    # field other than experiment bookkeeping is retained for the original native checks.
    raw = dict(raw_state)
    raw.pop("fixed_three_session",None)
    raw.update(stage="done",round=verdict["round"],completed_stages=list(stages),reached_stages=list(stages))
    info = {"scope":SCOPE,"merits_verdict_event":verdict["event_id"],"merits_verdict_sha256":verdict["hash"],
            "merits_ended_in_stage":stage,"native_merits_stages":stages,"post_disposition_stages":posts,
            "post_disposition_task_count":len(posts),"post_disposition_in_original_rubric":False,
            "merits_work_product_files_sha256":artifact_sha,
            "note":"Post-disposition tasks are genuine experimental work, audited separately; original merits points and applicability use only the opportunities and evidence through the original effective order."}
    return raw,prefix,info
