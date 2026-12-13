"""Registered source-scoped loader and unchanged original-example compatibility."""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime
from pathlib import Path

from .registry import registration, handler, verify_adapter, registered_protocol, validate_schedule, FIXED_FOUR_PROTOCOL
from .reference_runtime import reference_module

# Retained import compatibility for original fixed-three-round example clients.
# Actual run/score identities always use world.execution_protocol.
EXECUTION_PROTOCOL = "fixed-three-round-v1"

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
    def __new__(cls, root):
        manifest = _read(Path(root).resolve() / 'manifest.json')
        row = registration(manifest['case_id'])
        if row['kind'] == 'reference_fixed_three':
            return reference_module('engine.world').World(root)
        return super().__new__(cls)

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.case = self.root.parent
        self.manifest = _read(self.root / "manifest.json")
        self.raw_manifest = copy.deepcopy(self.manifest)
        self.registration = registration(self.manifest['case_id'])
        verify_adapter(self.registration)
        self.case_extension = _read(self.case / self.registration['extension'])
        if self.case_extension['case_id'] != self.manifest['case_id']:
            raise WorldError('extension_case_mismatch')
        self.declared_rounds = self.manifest.get('simulation_round_count')
        if self.declared_rounds != self.registration['rounds']:
            raise WorldError('registered_case_round_count_mismatch')
        self.task = (self.root / "task.md").read_text(encoding="utf-8")
        self.procedure = _read(self.root / "procedure.json")
        self.stages = self.procedure
        stage_ids = [stage["stage_id"] for stage in self.procedure]
        if (len(stage_ids) != len(set(stage_ids)) or self.procedure[-1]["kind"] != "jury"
                or self.procedure[-1]["round"] != self.declared_rounds):
            raise WorldError("invalid_fixed_round_terminal_schedule")
        validate_schedule(self.procedure, self.declared_rounds)
        self.execution_protocol = registered_protocol(self.registration)
        manifest_protocol = self.manifest.get('execution_protocol')
        if ((self.execution_protocol == FIXED_FOUR_PROTOCOL and manifest_protocol != self.execution_protocol)
                or (manifest_protocol == FIXED_FOUR_PROTOCOL and self.execution_protocol != manifest_protocol)):
            raise WorldError('case_manifest_and_registration_execution_protocol_differ')
        if self.execution_protocol == FIXED_FOUR_PROTOCOL:
            round_seq = [s['round'] for s in self.procedure]
            if round_seq != sorted(round_seq) or round_seq[0] != 0:
                raise WorldError('fixed_four_requires_pretrial_then_ordered_rounds')
        self.execution_policy = {
            "protocol": self.execution_protocol,
            "required_rounds": list(range(1, self.declared_rounds + 1)),
            "ordered_stages": [stage["stage_id"] for stage in self.procedure],
            "final_stage": self.procedure[-1]["stage_id"],
            "terminal_motion_policy": self.registration["terminal_motion_policy"],
            'note': self.registration['procedure_note'],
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
            if not path.is_relative_to(self.root):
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
        if rounds != set(range(1, self.declared_rounds + 1)):
            raise WorldError("case_does_not_define_declared_rounds")

    def execution_completion(self, state: dict, events: list) -> dict:
        """Deterministic audit of declared stages; never infer omitted hearings."""
        if self.execution_protocol == FIXED_FOUR_PROTOCOL:
            return self._fixed_four_completion(state, events)
        terminated = handler(self.registration, "completion")(self, state, events)
        if terminated is not None:
            return terminated
        expected = self.execution_policy["ordered_stages"]
        visited = list(dict.fromkeys(e.get("stage_id") for e in events
                                    if e.get("kind") == "stage_entered"))
        completed = list(state.get("completed_stages", []))
        visited_rounds = sorted({self.stage_by_id[s]["round"] for s in visited
                                 if s in self.stage_by_id and self.stage_by_id[s]["round"] > 0})
        verdict_events = [e for e in events if e.get("kind") == "verdict"]
        flags = state.get("flags", {})
        complete = (state.get("execution_protocol") == self.execution_protocol
                    and state.get("stage") == "done"
                    and visited == expected and completed == expected
                    and visited_rounds == self.execution_policy["required_rounds"]
                    and bool(flags.get("verdict_done")) and bool(flags.get("verdict"))
                    and len(verdict_events) == 1
                    and verdict_events[0].get("stage_id") == self.execution_policy["final_stage"])
        complete = complete and handler(self.registration, "normal_completion")(self,state,events)
        return {"protocol": self.execution_protocol,
                "expected_rounds": self.execution_policy["required_rounds"],
                "visited_rounds": visited_rounds,
                "expected_stages": expected, "visited_stages": visited,
                "completed_stages": completed,
                "missing_stages": [s for s in expected if s not in completed],
                "complete": complete}

    def _fixed_four_completion(self, state, events):
        # The common chronology check comes before (and cannot be bypassed by)
        # the plugin's substantive jury/order check. Do not deduplicate stage
        # events: even a duplicated real entry is an invalid traversal.
        expected = self.execution_policy['ordered_stages']
        final = expected[-1]
        visits = [(n,e) for n,e in enumerate(events) if e.get('kind') == 'stage_entered']
        ids = [e.get('stage_id') for _,e in visits]
        rounds = sorted({self.stage_by_id[s]['round'] for s in ids if s in self.stage_by_id and self.stage_by_id[s]['round'] > 0})
        completed = state.get('completed_stages') or []
        verdicts = [(n,e) for n,e in enumerate(events) if e.get('kind') == 'verdict']
        orders = [(n,e) for n,e in enumerate(events) if e.get('kind') == 'court_terminated']
        votes = [(n,e) for n,e in enumerate(events) if e.get('kind') == 'jury_vote']
        flags = state.get('flags') or {}
        raw = (state.get('case_extension') or {}).get('court_state') or {}
        term = raw.get('court_termination')
        basis = None
        complete = (
            state.get('execution_protocol') == FIXED_FOUR_PROTOCOL and state.get('stage') == 'done' and
            state.get('round') == 4 and rounds == [1,2,3,4] and ids == expected and completed == expected and
            all(e.get('round') == self.stage_by_id[e['stage_id']]['round'] for _,e in visits) and
            flags.get('verdict_done') is True and bool(flags.get('verdict')) and len(verdicts) == 1 and
            verdicts[0][0] > visits[-1][0] and verdicts[0][1].get('stage_id') == final and verdicts[0][1].get('round') == 4)
        # An incomplete or first-step-paused state may have no plugin snapshot.
        # Never invoke its normal-completion validator on those partial states.
        if complete:
            last = verdicts[0][1]
            complete = (last.get('actor') == 'R_JUDGE' and bool(raw.get('verdict')) and
                        last.get('meta',{}).get('result') == flags.get('verdict_dispositions') == raw['verdict'])
        if complete:
            if term:
                complete = (len(orders) == 1 and visits[-1][0] < orders[0][0] < verdicts[0][0] and
                            orders[0][1].get('actor') == 'R_JUDGE' and orders[0][1].get('stage_id') == final and
                            orders[0][1].get('meta',{}).get('result') == term and term.get('stage') == final and
                            verdicts[0][1].get('actor') == 'R_JUDGE' and term.get('actual_entered_stages') == expected and
                            not votes and not raw.get('votes') and not raw.get('ballot_inputs'))
                if complete: basis = 'final_all_count_court_order'
            else:
                jury = raw.get('votes') or {}
                captured = raw.get('ballot_inputs') or {}
                complete = (not orders and bool(votes) and len(votes) == len(jury)
                            and {e.get('actor') for _,e in votes} == set(jury) == set(captured)
                            and all(visits[-1][0] < n < verdicts[0][0] and e.get('stage_id') == final
                                    and e.get('round') == 4 and e.get('meta',{}).get('result',{}).get('input_sha256')
                                    == captured[e['actor']].get('input_sha256') for n,e in votes))
                if complete: basis = 'final_jury_on_surviving_counts'
        semantic = bool(complete and handler(self.registration,'normal_completion')(self,state,events))
        return {'protocol': self.execution_protocol, 'expected_rounds': [1,2,3,4], 'visited_rounds': rounds,
                'expected_stages': list(expected), 'visited_stages': ids, 'completed_stages': completed,
                'missing_stages': [s for s in expected if s not in completed],
                'terminal_stage': final, 'termination_kind': basis if semantic else None,
                'native_semantic_validation': semantic, 'complete': semantic}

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
