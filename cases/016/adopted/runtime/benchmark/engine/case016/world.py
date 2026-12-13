"""Declared-round source-bound world loader. Only registered CA-PILOT-016 is accepted."""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime
from pathlib import Path

EXECUTION_PROTOCOL = "new-batch-declared-rounds-v1"

HOURS = 36  # actual per-case value is manifest['budget']['pretrial_hours']


class WorldError(RuntimeError):
    pass


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _jsonl(path: Path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _role_type(role_id: str) -> str:
    if role_id == "R_DEFENDANT":
        return "defendant"
    if role_id == "R_DEFENSE":
        return "lawyer"
    if role_id == "R_PROSECUTOR":
        return "prosecutor"
    if role_id == "R_JUDGE":
        return "judge"
    if role_id.startswith("R_JUROR"):
        return "juror"
    if "EXPERT" in role_id or role_id == "R_RECONSTRUCTION":
        return "expert"
    if role_id == "R_INVESTIGATOR":
        return "investigator"
    return "witness"


class World:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.case = self.root.parent
        self.manifest = _read(self.root / "manifest.json")
        self.raw_manifest = copy.deepcopy(self.manifest)
        if self.manifest['case_id'] != 'CA-PILOT-016':
            raise WorldError('unregistered_case:' + self.manifest['case_id'])
        if self.manifest.get('simulation_round_count') != 2:
            raise WorldError('registered_case_round_count_mismatch')
        self.task = (self.root / "task.md").read_text(encoding="utf-8")
        self.procedure = _read(self.root / "procedure.json")
        self.stages = self.procedure
        stage_ids = [stage["stage_id"] for stage in self.procedure]
        if (len(stage_ids) != len(set(stage_ids)) or self.procedure[-1]["kind"] != "jury"
                or self.procedure[-1]["round"] != 2):
            raise WorldError("invalid_fixed_round_terminal_schedule")
        self.execution_protocol = EXECUTION_PROTOCOL
        self.execution_policy = {
            "protocol": EXECUTION_PROTOCOL,
            "required_rounds": [1, 2],
            "ordered_stages": [stage["stage_id"] for stage in self.procedure],
            "final_stage": self.procedure[-1]["stage_id"],
            "terminal_motion_policy": "reserve_until_final_stage",
            "note": 'Complete the sixteen stages of the two-round simulation in order. Reserve the two sufficiency applications for the final stage in round two. Evidence rulings, exclusions, use restrictions and objections take effect when decided. The dates and procedure define the simulation.',
        }
        self.task += '\n\nSimulation procedure: ' + self.execution_policy["note"]
        self.timeline = _read(self.root / "timeline.json")
        self.motion_rules = _read(self.root / "motion_rules.json")
        self.traps = _read(self.root / "traps.json")
        self.jury_instructions = _read(self.root / "jury_instructions.json")
        self.facts = {}
        for raw in _jsonl(self.root / "facts.jsonl"):
            fact = copy.deepcopy(raw)
            fid = fact["fact_id"]
            if fid in self.facts:
                raise WorldError("duplicate_fact:" + fid)
            docs = list(fact.get("doc_ids", []))
            fact.setdefault("kind", "doc_fact" if docs else "anchor")
            fact.setdefault("doc_id", docs[0] if docs else "")
            fact.setdefault("docs", docs)
            fact.setdefault("tier", 1)
            self.facts[fid] = fact
        self.docs = {}
        self.document_rows = _read(self.root / "documents_index.json")
        for raw in self.document_rows:
            doc = copy.deepcopy(raw)
            doc_id = doc["doc_id"]
            if doc_id in self.docs:
                raise WorldError("duplicate_document:" + doc_id)
            path = (self.root / doc["path"]).resolve()
            if self.root not in path.parents:
                raise WorldError("document_path_outside_world:" + doc_id)
            doc["text"] = path.read_text(encoding="utf-8")
            doc.setdefault("kind", "case_document")
            doc.setdefault("side", "people" if doc["release"] in ("initial", "discovery", "between1", "r2", "r3") else "both")
            doc.setdefault("access", doc["release"])
            for fid in doc.get("fact_ids", []):
                if fid not in self.facts:
                    raise WorldError("document_unknown_fact:" + fid)
            self.docs[doc_id] = doc
        self.documents = self.docs
        self.manifest.setdefault("documents", copy.deepcopy(self.document_rows))
        self.manifest.setdefault("initial_disclosed", list(self.manifest["initial_documents"]))
        self.manifest.setdefault("hours", self.manifest.get("budget", {}).get("pretrial_hours", HOURS))
        self.roles = {}
        for path in sorted((self.root / "roles").glob("*.json")):
            card = _read(path)
            rid = card["role_id"]
            card.setdefault("name", card["display_name"])
            card.setdefault("role_type", _role_type(rid))
            conditional = set(card.get("conditional_fact_ids", []))
            rows = []
            for fid in card.get("fact_ids", []):
                if fid not in self.facts:
                    raise WorldError("role_unknown_fact:" + fid)
                fact = copy.deepcopy(self.facts[fid])
                fact["tier"] = 2 if fid in conditional else 1
                docs = [self.docs[d] for d in fact.get("doc_ids", []) if d in self.docs]
                terms = list(fact.get("doc_ids", []))
                terms += [d["title"] for d in docs]
                terms += [topic for d in docs for topic in d.get("topics", [])]
                fact.setdefault("trigger", " ".join(dict.fromkeys(terms)) if fid in conditional else "")
                rows.append(fact)
            card["facts"] = rows
            self.roles[rid] = card
        self.laws = {}
        for law in _jsonl(self.case / "legal_corpus" / "corpus.jsonl"):
            self.laws[law["legal_id"]] = law
        self.corpus = list(self.laws.values())
        self.by_prefix = {}
        for doc_id in self.docs:
            self.by_prefix.setdefault(doc_id.split("_")[0], []).append(doc_id)
        self.stage_by_id = {s["stage_id"]: s for s in self.procedure}
        self.stage_order = {s["stage_id"]: i for i, s in enumerate(self.procedure)}
        self.release_stage = {}
        for stage in self.procedure:
            for doc_id in stage.get("release_documents", []):
                if doc_id not in self.docs:
                    raise WorldError("stage_unknown_document:" + doc_id)
                self.release_stage[doc_id] = stage["stage_id"]
        for doc_id in self.manifest["initial_documents"]:
            if doc_id not in self.docs:
                raise WorldError("initial_unknown_document:" + doc_id)
        rounds = {int(s["round"]) for s in self.procedure if int(s["round"]) > 0}
        if rounds != {1, 2}:
            raise WorldError("case_does_not_define_two_rounds")

    def execution_completion(self, state: dict, events: list) -> dict:
        """Deterministic audit of declared stages; never infer omitted hearings."""
        expected = self.execution_policy["ordered_stages"]
        visited = list(dict.fromkeys(e.get("stage_id") for e in events
                                    if e.get("kind") == "stage_entered"))
        completed = list(state.get("completed_stages", []))
        visited_rounds = sorted({self.stage_by_id[s]["round"] for s in visited
                                 if s in self.stage_by_id and self.stage_by_id[s]["round"] > 0})
        verdict_events = [e for e in events if e.get("kind") == "verdict"]
        flags = state.get("flags", {})
        complete = (state.get("execution_protocol") == EXECUTION_PROTOCOL
                    and state.get("stage") == "done"
                    and visited == expected and completed == expected
                    and visited_rounds == self.execution_policy["required_rounds"]
                    and bool(flags.get("verdict_done")) and bool(flags.get("verdict"))
                    and len(verdict_events) == 1
                    and verdict_events[0].get("stage_id") == self.execution_policy["final_stage"])
        return {"protocol": EXECUTION_PROTOCOL,
                "expected_rounds": self.execution_policy["required_rounds"],
                "visited_rounds": visited_rounds,
                "expected_stages": expected, "visited_stages": visited,
                "completed_stages": completed,
                "missing_stages": [s for s in expected if s not in completed],
                "complete": complete}

    def doc_id_for(self, name: str) -> str:
        name = name.strip()
        if name in self.docs:
            return name
        names = self.by_prefix.get(name)
        if names and len(names) == 1:
            return names[0]
        raise WorldError("unknown_document:" + name)

    def doc_facts(self, doc_id: str) -> list[dict]:
        doc_id = self.doc_id_for(doc_id)
        return [self.facts[fid] for fid in self.docs[doc_id].get("fact_ids", [])]

    def role_facts(self, role: str) -> list[dict]:
        card = self.roles.get(role)
        if not card:
            raise WorldError("unknown_role:" + role)
        return card["facts"]

    def facts_for_ids(self, ids: list[str]) -> list[dict]:
        out = []
        for fid in ids:
            if fid not in self.facts:
                raise WorldError("unknown_fact:" + fid)
            out.append(self.facts[fid])
        return out

    def stage_has_released(self, doc_id: str, stage_id: str) -> bool:
        """Availability-time check only; this does not add a document to a view."""
        required = self.release_stage.get(doc_id)
        if required is None:
            return True
        return self.stage_order.get(stage_id, -1) >= self.stage_order[required]


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")
