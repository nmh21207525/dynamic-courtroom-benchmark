"""Load a finished run for scoring/analysis."""
from __future__ import annotations
import json
from pathlib import Path


class Run:
    def __init__(self, run_dir: Path):
        self.dir = Path(run_dir)
        self.events = [json.loads(l) for l in
                       (self.dir / "author_events.jsonl").read_text(encoding="utf-8").splitlines()
                       if l.strip()]
        self.state = json.loads((self.dir / "state.json").read_text(encoding="utf-8"))
        p = self.dir / "summary.json"
        self.summary = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def query(self, kind=None, stage=None, actor=None):
        out = self.events
        if kind is not None:
            kinds = {kind} if isinstance(kind, str) else set(kind)
            out = [e for e in out if e["kind"] in kinds]
        if stage is not None:
            stages = {stage} if isinstance(stage, str) else set(stage)
            out = [e for e in out if e["stage_id"] in stages]
        if actor is not None:
            out = [e for e in out if e["actor"] == actor]
        return out

    def actions(self, action=None, stage=None):
        out = [e for e in self.query("action", stage)]
        if action:
            out = [e for e in out if e["meta"].get("action") == action]
        return out

    def read_docs(self):
        return list(self.state.get("read", []))

    def motion(self, name):
        return [m for m in self.state.get("motions", []) if m["motion"] == name]

    def ledger(self):
        return self.state.get("hours_used", 0.0)
