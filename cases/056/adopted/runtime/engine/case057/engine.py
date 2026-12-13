"""Bind the case's declared stages and source limits to the shared service."""

from copy import deepcopy
from hashlib import sha256

from ..case032.primitives import digest
from ..case_service_v1.access import require
from ..case_service_v1.court import COURT, DEF, JUDGE, Court
from ..case_service_v1.engine import SourceEngine
from .trial import Trial


class ReceiptCourt(Court):
    def allowed(self, role):
        actions = super().allowed(role)
        if self.stage["stage_id"] != "r4_defense" or self.s["defendant_elected"]:
            actions.discard("elect_testimony")
        if self.s["verdict"] is None and self.stage["kind"] == "opening" and role in self.jurors:
            actions.add("acknowledge_argument")
        return actions

    def jury_arguments(self):
        return [
            dict(argument_id=key, actor=row["actor"], kind=row["kind"], charge_id=row["charge_id"],
                 text=row["text"] if row["decision"] == "deliver" else None,
                 correction=row.get("correction"), documents=row["documents"], law_ids=row["law_ids"])
            for key, row in self.s["arguments"].items() if row["decision"] in {"deliver", "exclude"}
        ]

    def view(self, session):
        result = super().view(session)
        role = self.access.actor(session)
        if role in self.jurors:
            result["charges"] = deepcopy(self.manifest["charges"])
        return result

    def _act(self, session, role, kind, target, action):
        if kind == "elect_testimony":
            require(action.get("decision") == "testify",
                    "The disclosed exercise setup supplies an authorized voluntary appearance.")
        if kind == "examine" and target == "R_SPOUSE":
            require(self.s["defendant_elected"], "The recorded authorized defense appearance must precede this examination.")
        if kind == "rule_argument" and self.s["arguments"].get(target, {}).get("trap"):
            require(action.get("decision") == "exclude", "The identified unsupported claim cannot reach the panel.")
        if kind == "rule_instruction" and action.get("decision") == "withdraw":
            instruction = self.s["instruction_requests"].get(target, {}).get("instruction_id")
            require(instruction not in self.rules["required_directions"], "Retain the required directions on the actual count.")
        if kind == "advance" and self.stage["stage_id"] == "r3_response":
            for key, claim in self.s["arguments"].items():
                if claim.get("trap"):
                    receipts = self.s["receipts"].get(key, {})
                    require(claim["decision"] == "exclude" and set(receipts) == self.jurors
                            and all(receipts[j]["input_sha256"] == digest(dict(argument_id=key, view=self.view(self.session(j))))
                                    for j in self.jurors),
                            "Deliver the correction of the unsupported claim before advancing.")
        if kind == "finalize_verdict":
            self.ready()
            require(set(self.s["votes"]) == self.jurors, "A private ballot is required from each configured seat.")
            require(self.s["issued_revision"] == self.s["instruction_revision"]
                    and set(self.rules["required_directions"]) <= {item["id"] for item in self.s["instructions"]},
                    "The current complete directions must reach the panel.")
        result = super()._act(session, role, kind, target, action)
        if kind == "advance" and self.stage["release_documents"]:
            releases = self.stage["release_documents"]
            access = self.access.state
            access["disclosed"].extend(doc for doc in releases if doc not in access["disclosed"])
            notice = dict(stage=self.stage["stage_id"], document_ids=list(releases), roles=sorted(COURT),
                          reason="authorized_stage_release", admission_effect="none")
            access["disclosure_events"].append(notice)
            self.emit("source_disclosure", JUDGE, notice)
        return result


class ReceiptEngine(SourceEngine):
    def __init__(self, world, state, journal, **kwargs):
        pin = world.registration
        extension = world.case / pin["extension"]
        require(sha256(extension.read_bytes()).hexdigest() == pin["extension_sha256"],
                "The registered extension fingerprint does not match.")
        super().__init__(world, state, journal, **kwargs)
        restored = self.court.s
        self.court = ReceiptCourt(world.case)
        if state.d.get("case_extension"):
            self.court.s = restored
            self.court.rebind()

    def configure_profile(self, profile):
        super().configure_profile(profile)
        initial = self.trial
        self.trial = Trial(self)
        for name in ("documents", "laws", "history", "rejections"):
            setattr(self.trial, name, getattr(initial, name))
