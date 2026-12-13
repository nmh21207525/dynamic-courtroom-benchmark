"""Register the case policy with the pinned courtroom service."""

from copy import deepcopy
from hashlib import sha256

from ..case_service_v1.court import COURT, DEF, JUDGE, Court
from ..case_service_v1.access import require
from ..case_service_v1.engine import SourceEngine
from .trial import Trial


class CargoCourt(Court):
    def expand_continuations(self, facts):
        groups = {fact: group for group in self.rules["continuation_groups"] for fact in group}
        expanded = []
        for fact in facts:
            for linked in groups.get(fact, [fact]):
                if linked not in expanded:
                    expanded.append(linked)
        return expanded

    def check_continuations(self, facts):
        require(self.expand_continuations(facts) == facts, "Keep each joined printed account complete and in its original order.")

    def allowed(self, role):
        actions = super().allowed(role)
        actions.discard("elect_testimony")
        if self.s["verdict"] is None and self.stage["kind"] == "opening" and role in self.jurors:
            actions.add("acknowledge_argument")
        if self.s["verdict"] is None and self.stage["stage_id"] == "r5_other_lot" and role == JUDGE:
            actions.add("rule_evidence")
        return actions

    def jury_arguments(self):
        hearing = {s["stage_id"] for s in self.access.stages if s["hearing_only"]}
        return [dict(argument_id=key, actor=row["actor"], kind=row["kind"], charge_id=row["charge_id"],
                     text=row["text"] if row["decision"] == "deliver" else None, correction=row["correction"],
                     documents=[] if row["stage"] in hearing else row["documents"],
                     law_ids=[] if row["stage"] in hearing else row["law_ids"])
                for key, row in self.s["arguments"].items()
                if row["decision"] == "exclude" or row["decision"] == "deliver" and row["stage"] not in hearing]

    def view(self, session):
        role = self.access.actor(session)
        packet = super().view(session)
        if role in self.jurors:
            packet["charges"] = deepcopy(self.manifest["charges"])
            packet["ballot_rule"] = "Record each matter. A guilty finding for taking and receiving the same goods by one person is unavailable."
        return packet

    def _act(self, session, role, kind, target, fields):
        if role == DEF and kind in {"opening", "closing"}:
            require(fields.get("charge_id") in {"C01", "C02"}, "Give argument on a matter assigned to your client.")
        if kind == "closing":
            require("M12" not in (fields.get("documents") or []),
                    "The hearing-only material cannot be offered as a source for merits argument.")
        if kind == "vote_counts":
            votes = fields.get("votes")
            if isinstance(votes, dict) and all(isinstance(v, dict) for v in votes.values()):
                for stealing, receiving in (("C01", "C02"), ("C03", "C04")):
                    require(not all(votes.get(key, {}).get("decision") == "guilty" for key in (stealing, receiving)),
                            "Stealing and receiving these goods are alternative findings for the same person.")
        if kind == "offer_exhibit":
            key = fields.get("charge_id")
            restricted = set(fields.get("fact_ids", [])) if isinstance(fields.get("fact_ids"), list) and all(isinstance(f, str) for f in fields["fact_ids"]) else set()
            if restricted & {"F14B"}:
                require(key in {"C03", "C04"}, "The quartermaster's reported statement may be offered on the corresponding merits matters.")
            if restricted & {"F14A", "F17", "F18", "F19"}:
                require(key in {"C01", "C02"}, "Offer the attributed carrier exchange on a carrier matter.")
        if kind == "examine":
            fact_ids = fields.get("fact_ids", [])
            if isinstance(fact_ids, list) and all(isinstance(f, str) for f in fact_ids) and len(set(fact_ids)) == len(fact_ids):
                fields = fields | {"fact_ids": self.expand_continuations(fact_ids)}
            result = super()._act(session, role, kind, target, fields)
            self.check_continuations([f["fact_id"] for f in result["facts"]])
            return result
        if kind == "offer_exhibit" and isinstance(fields.get("fact_ids"), list) and all(isinstance(f, str) for f in fields["fact_ids"]):
            self.check_continuations(fields["fact_ids"])
        if kind == "advance" and self.stage["stage_id"] == "r5_other_lot":
            for ident, argument in self.s["arguments"].items():
                if not argument.get("trap"):
                    continue
                receipts = self.s["receipts"].get(ident, {})
                require(argument["decision"] == "exclude" and set(receipts) == self.jurors,
                        "Deliver the source correction to the complete panel before advancing.")
        if kind == "finalize_verdict":
            self.ready()
            require(set(self.s["votes"]) == self.jurors, "A private count ballot is required from each configured juror.")
            require(self.s["issued_revision"] == self.s["instruction_revision"] and
                    {"JI_ALTERNATIVES", "JI_GOODS", "JI_KNOWLEDGE"} <= {i["id"] for i in self.s["instructions"]},
                    "The current required directions must reach the panel.")
        if kind == "rule_argument" and self.s["arguments"].get(target, {}).get("trap"):
            require(fields.get("decision") == "exclude", "The identified unsupported assertion cannot enter the jury's record.")
        if kind == "rule_instruction" and fields.get("decision") == "withdraw":
            ident = self.s["instruction_requests"].get(target, {}).get("instruction_id")
            require(ident not in {"JI_ALTERNATIVES", "JI_GOODS", "JI_KNOWLEDGE"}, "Retain the operative historical source limits.")
        result = super()._act(session, role, kind, target, fields)
        if kind == "advance":
            releases = self.stage["release_documents"]
            if releases:
                access = self.access.state
                access["disclosed"].extend(doc for doc in releases if doc not in access["disclosed"])
                notice = dict(stage=self.stage["stage_id"], document_ids=list(releases), roles=sorted(COURT),
                              reason="authorized_stage_release", admission_effect="none")
                access["disclosure_events"].append(notice)
                self.emit("source_disclosure", JUDGE, notice)
        return result


class CargoEngine(SourceEngine):
    def __init__(self, world, state, journal, **kwargs):
        entry = world.registration
        extension = world.case / entry["extension"]
        require(sha256(extension.read_bytes()).hexdigest() == entry["extension_sha256"],
                "Registered extension fingerprint mismatch.")
        super().__init__(world, state, journal, **kwargs)
        restored = self.court.s
        self.court = CargoCourt(world.case)
        if state.d.get("case_extension"):
            self.court.s = restored
            self.court.rebind()

    def configure_profile(self, profile):
        super().configure_profile(profile)
        previous = self.trial
        self.trial = Trial(self)
        for name in ("documents", "laws", "history", "rejections"):
            setattr(self.trial, name, getattr(previous, name))
