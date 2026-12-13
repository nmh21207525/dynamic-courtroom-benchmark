"""Versioned experimental session controller for 021–024. Never reopens the native court."""
from __future__ import annotations
import copy
import hashlib
import json
from functools import lru_cache
from pathlib import Path

PROTOCOL = "strict-three-session-v2"
CASES = frozenset("CA-PILOT-" + n for n in ("021","022","023","024"))
ACTOR = "BENCHMARK_COORDINATOR"
POST = "post_disposition_work"
FINISH = "experiment_completed"

def digest(obj):
    raw = json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode("utf8")
    return hashlib.sha256(raw).hexdigest()

def require(value, msg):
    if not value: raise ValueError("fixed3: "+msg)

def files_digest(folder):
    folder = Path(folder)
    require(not folder.is_symlink(), "unexpected artifacts symlink")
    rows = {}
    if folder.exists():
        for f in sorted(folder.rglob("*")):
            require(not f.is_symlink(), "unexpected linked artifact")
            if f.is_file(): rows[f.relative_to(folder).as_posix()] = hashlib.sha256(f.read_bytes()).hexdigest()
    return digest(rows)

def verify_chain(events):
    prev="0"*64
    for n,e in enumerate(events,1):
        require(e["event_id"]==f"E{n:05d}" and e["seq"]==n and e["prev_hash"]==prev,
                "invalid journal sequence")
        payload={k:v for k,v in e.items() if k!="hash"}
        wire=json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False)
        h=hashlib.sha256((prev+wire).encode("utf8")).hexdigest()
        require(e["hash"]==h,"native/session journal hash mismatch")
        prev=h

def terms(native_state):
    return native_state.get("court_termination") or native_state.get("termination")

def selected(events, kind): return [e for e in events if e.get("kind")==kind]
def visits(events): return [e["stage_id"] for e in selected(events,"stage_entered")]

def boundary(world, state, events, artifacts_hash):
    native=state["case_extension"]["court_state"]; term=terms(native)
    orders=selected(events,"court_terminated"); verdicts=selected(events,"verdict")
    require(type(term) is dict and len(orders)==len(verdicts)==1,"a unique native order and verdict are required")
    o,v=orders[0], verdicts[0]
    require(o["stage_id"]==v["stage_id"]==term["stage"] and
            o["seq"]<v["seq"] and o["meta"]["result"]==term,"order/verdict mismatch")
    require(isinstance(native["verdict"],dict) and native["verdict"],"missing native dispositions")
    return dict(protocol=PROTOCOL,case_id=world.manifest["case_id"],stage_id=v["stage_id"],
                decisions=copy.deepcopy(native["verdict"]), verdict_event_id=v["event_id"],
                verdict_event_hash=v["hash"],termination_event_id=o["event_id"],termination_event_hash=o["hash"],
                native_event_count=len(events),native_head=events[-1]["hash"],
                native_court_sha256=digest(native),artifact_tree_sha256=artifacts_hash)

def reconstructed_merits(world,state,events,checkpoint):
    stage=checkpoint["stage_id"]; expected=world.execution_policy["ordered_stages"]
    i=expected.index(stage); count=checkpoint["native_event_count"]; prefix=events[:count]
    require(0<count<=len(events) and prefix[-1]["hash"]==checkpoint["native_head"],"merits prefix lost")
    native={**state,"stage":"done","round":world.stage_by_id[stage]["round"],
            "completed_stages":expected[:i+1]}
    require(visits(prefix)==expected[:i+1] and boundary(world,native,prefix,checkpoint["artifact_tree_sha256"])==checkpoint,"merits snapshot mismatch")
    proof=world._native_execution_completion(native,prefix)
    require(proof["complete"] is True and proof.get("termination"),"native terminal proof failed")
    return proof,prefix

def _progress(world,state,events):
    expected=world.execution_policy["ordered_stages"]
    entered=visits(events); complete=state.get("completed_stages",[])
    return dict(protocol=PROTOCOL,expected_rounds=[1,2,3],expected_stages=expected,visited_stages=entered,
                visited_rounds=sorted({world.stage_by_id[s]["round"] for s in entered if s in world.stage_by_id and world.stage_by_id[s]["round"]>0}),
                completed_stages=complete,missing_stages=[s for s in expected if s not in complete],
                merits_cutoff=None,post_disposition_stages=[],complete=False)

def completion(world,state,events):
    result=_progress(world,state,events)
    # A snapshot in the middle of an unfinished step is never eligible for scores.
    v2=state.get("fixed_three_session") or {}
    b=v2.get("cutoff")
    result["merits_cutoff"]=b
    if state.get("stage")!="done": return result
    expected=result["expected_stages"]
    try:
        require(state.get("execution_protocol")==PROTOCOL and v2.get("protocol")==PROTOCOL,"wrong/missing session protocol")
        verify_chain(events)
        require(result["visited_stages"]==result["completed_stages"]==expected and result["visited_rounds"]==[1,2,3],
                "all stages must be entered and completed in their authored order")
        finishes=selected(events,FINISH); works=selected(events,POST)
        require(len(finishes)==1 and events[-1]==finishes[0] and finishes[0]["actor"]==ACTOR and finishes[0]["stage_id"]==expected[-1],"missing or misplaced experiment finish")
        if b is not None:
            native_proof,prefix=reconstructed_merits(world,state,events,b)
            require(b["stage_id"]!=expected[-1],"redundant continuation after final stage")
            follow=expected[expected.index(b["stage_id"])+1:]
            suffix=events[len(prefix):-1]
            require(len(suffix)==2*len(follow),"unexpected post-disposition activity")
            records=[]
            from .fixed3_post import verify_saved
            for sid,entry,work in zip(follow,suffix[::2],suffix[1::2]):
                require(entry["kind"]=="stage_entered" and entry["actor"]==ACTOR and entry["meta"].get("mode")=="post_disposition"
                        and work["kind"]==POST and work["actor"]==ACTOR and work["stage_id"]==entry["stage_id"]==sid
                        and work["round"]==entry["round"]==world.stage_by_id[sid]["round"],"invalid replacement slot")
                record=work["meta"]["record"]
                require(verify_saved(record,sid,b,world,state["case_extension"]["court_state"]) is not False,"invalid post-disposition work")
                h=digest(record)
                require(work["meta"]["record_sha256"]==h,"record digest mismatch")
                records.append(dict(stage_id=sid,event_id=work["event_id"],record_sha256=h))
            require(v2["records"]==records,"session work ledger mismatch")
            result.update(post_disposition_stages=follow,merits_visited_stages=native_proof["visited_stages"],
                          native_termination=native_proof["termination"])
        else:
            require(not works and not v2.get("records"),"unbound replacement stage")
            require(world._native_execution_completion(state,events[:-1])["complete"] is True,"native final verdict not verified")
            require(len(selected(events[:-1],"verdict"))==1 and selected(events,"verdict")[0]["stage_id"]==expected[-1],"normal verdict not on final stage")
            result.update(merits_visited_stages=expected)
        end=finishes[0]["meta"]
        require(end==_envelope(state,expected),"experiment finish binding mismatch")
        result["complete"]=True
    except (ValueError,TypeError,KeyError,IndexError,RuntimeError,AssertionError) as exc:
        result["reason"]=str(exc)
    return result

def _envelope(state,expected):
    record=state["fixed_three_session"]
    return dict(protocol=PROTOCOL,required_stages=list(expected),merits_cutoff_sha256=digest(record["cutoff"]) if record.get("cutoff") else None,
                work_sha256=digest(record["records"]),native_dispositions_sha256=digest(state["case_extension"]["court_state"]["verdict"]))

class _MeritsConcluded(BaseException):
    """Unwind the current coordinator function, after the atomic native action has returned."""

@lru_cache(maxsize=4)
def wrap(klass):
    class SessionEngine(klass):
        def __init__(self,world,state,journal,**kw):
            entered=state.d.get("stage");rnd=state.d.get("round")
            super().__init__(world,state,journal,**kw)
            prior=state.d.setdefault("fixed_three_session",dict(protocol=PROTOCOL,cutoff=None,records=[]))
            require(prior["protocol"]==PROTOCOL,"session identity changed")
            if prior.get("cutoff"):
                b=prior["cutoff"]
                state.d.update(stage=entered,round=rnd)
                require(digest(self.court.s)==b["native_court_sha256"] and files_digest(self.run/"artifacts")==b["artifact_tree_sha256"],
                        "resumed post-disposition court state/artifacts changed")
                expected=world.execution_policy["ordered_stages"]; done=state.d["completed_stages"]
                require(done==expected[:len(done)] and entered==(expected[len(done)] if len(done)<len(expected) else "done"),
                        "resumed post-disposition cursor disagrees with actual completed stages")

        def _finish_experiment(self):
            st=self.state.d; order=self.world.execution_policy["ordered_stages"]
            require(st["completed_stages"]==order and st["stage"]=="done","cannot close experiment early")
            self.append(FINISH,ACTOR,order[-1],"All scheduled experimental sessions have completed. The native disposition is unchanged.",
                        meta=_envelope(st,order),audience=["reviewer"])

        def step(self):
            data=self.state.d; frame=data["fixed_three_session"]
            order=self.world.execution_policy["ordered_stages"]; b=frame["cutoff"]
            if b:
                from .fixed3_post import run_stage,verify_record
                i=len(data["completed_stages"])
                require(i<len(order) and data["stage"]==order[i],"invalid post-disposition cursor")
                sid=order[i]
                require(digest(self.court.s)==b["native_court_sha256"],"native merits changed after disposition")
                self.append("stage_entered",ACTOR,sid,"Scheduled post-disposition record work; no merits hearing or ballot.",
                            meta=dict(mode="post_disposition",effective_order=b["termination_event_id"]),audience=["reviewer"])
                record=run_stage(self,sid,b)
                require(verify_record(record,sid,b,engine=self) is not False,"invalid stage response record")
                require(digest(self.court.s)==b["native_court_sha256"] and files_digest(self.run/"artifacts")==b["artifact_tree_sha256"],
                        "post-disposition task altered the original court or lawyer artifacts")
                h=digest(record)
                work=self.append(POST,ACTOR,sid,"Actual work on an already effective disposition.",
                                 references=[b["termination_event_id"],b["verdict_event_id"]],meta=dict(record=record,record_sha256=h),audience=["reviewer"])
                frame["records"].append(dict(stage_id=sid,event_id=work["event_id"],record_sha256=h))
                data["completed_stages"].append(sid)
                data["stage"]=order[i+1] if i+1<len(order) else "done"
                data["round"]=self.world.stage_by_id[data["stage"] if data["stage"]!="done" else sid]["round"]
                if data["stage"]=="done": self._finish_experiment()
                return "running"
            sid=self.court.stage["stage_id"]
            # Run the original action in full, including its per-party consequences and ordered native events.
            # If a terminal action occurs before the final slot, halt template callbacks immediately *after*
            # the atomic action. Never ask for another witness, ruling, or vote in the closed native court.
            act=self.court.act
            def bound(*args,**kwargs):
                ans=act(*args,**kwargs)
                if self.court.s.get("verdict") and terms(self.court.s) and sid!=order[-1]: raise _MeritsConcluded()
                return ans
            self.court.act=bound
            try:
                try: rc=super().step()
                except _MeritsConcluded:
                    self.export_events();self.synchronize(sid);rc="running"
            finally: del self.court.act
            if data["stage"]!="done": return rc
            if sid==order[-1]:
                self._finish_experiment()
                return rc
            b=boundary(self.world,data,self.journal.entries,files_digest(self.run/"artifacts"))
            reconstructed_merits(self.world,data,self.journal.entries,b)
            require(b["stage_id"]==sid and data["completed_stages"]==order[:order.index(sid)+1],"cutoff stage mismatch")
            frame["cutoff"]=b
            nxt=order[order.index(sid)+1]
            data.update(stage=nxt,round=self.world.stage_by_id[nxt]["round"])
            return rc
    return SessionEngine
