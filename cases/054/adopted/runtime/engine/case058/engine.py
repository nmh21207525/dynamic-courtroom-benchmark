"""Apply the voluntary election and restricted source uses through the shared court."""

from copy import deepcopy
from hashlib import sha256

from ..case032.primitives import digest
from ..case_service_v1.access import require
from ..case_service_v1.court import COURT, DEF, JUDGE, Court
from ..case_service_v1.engine import SourceEngine
from .evidence_receipts import expand_continuations
from .trial import Trial


class OrderCourt(Court):
    authorized_election = None

    def allowed(self, role):
        actions = super().allowed(role)
        stage, kind = self.stage["stage_id"], self.stage["kind"]
        if role == DEF and stage == "r4_choice" and "election_decision" not in self.s:
            actions.add("elect_testimony")
        else:
            actions.discard("elect_testimony")
        if role == JUDGE and stage in {"r4_defense", "r5_recall"} and stage not in self.s["closures"]:
            actions.update(("examine", "offer_exhibit"))
        if role in self.jurors and kind == "opening":
            actions.add("acknowledge_argument")
        return actions

    def jury_arguments(self):
        return [dict(argument_id=key, actor=arg["actor"], kind=arg["kind"], charge_id=arg["charge_id"],
                     text=arg["text"] if arg["decision"] == "deliver" else None,
                     correction=arg.get("correction"), documents=arg["documents"], law_ids=arg["law_ids"])
                for key, arg in self.s["arguments"].items() if arg["decision"] in {"deliver", "exclude"}]

    def view(self, session):
        view = super().view(session)
        role = self.access.actor(session)
        if role in COURT and not self.s["defendant_elected"]:
            view["witness_catalog"] = [w for w in view["witness_catalog"] if w["role_id"] != "R_ACCUSED"]
        if role in self.jurors:
            view["charges"] = deepcopy(self.manifest["charges"])
        return view

    def _act(self, session, role, kind, target, action):
        stage = self.stage["stage_id"]
        if kind == "elect_testimony":
            require(role == DEF and stage == "r4_choice" and action.get("decision") == self.authorized_election,
                    "Only the accused's voluntary election can authorize this action.")
        if kind == "examine" and isinstance(action.get("fact_ids"), list):
            action = dict(action, fact_ids=expand_continuations(action["fact_ids"], self.rules["continuation_groups"]))
        if kind == "offer_exhibit":
            facts = action.get("fact_ids", [])
            require(expand_continuations(facts, self.rules["continuation_groups"]) == facts,
                    "Keep each joined printed passage complete and in order.")
        if kind == "closing" and "M12" in action.get("documents", []):
            require(any(entry["charge_id"] == action.get("charge_id") and entry["fact"]["fact_id"] == "F22"
                        for entry in self.jury_evidence()), "Use the recall citation only within its admitted count and purpose.")
        if kind == "rule_argument" and self.s["arguments"].get(target, {}).get("trap"):
            require(action.get("decision") == "exclude", "The unsupported firsthand attribution cannot go to the jury.")
        if kind == "rule_instruction" and action.get("decision") == "withdraw":
            request = self.s["instruction_requests"].get(target, {})
            require(request.get("instruction_id") not in self.rules["required_directions"],
                    "These directions are required on the assigned charges and the scope of evidence.")
        if kind == "advance" and stage == "r4_choice":
            require(self.s.get("election_decision") in {"testify", "decline"}, "Record the actual choice before proceeding.")
        if kind == "advance" and stage == "r3_bank":
            for key, argument in self.s["arguments"].items():
                if argument.get("trap"):
                    receipts = self.s["receipts"].get(key, {})
                    require(argument["decision"] == "exclude" and set(receipts) == self.jurors and all(
                        receipt["input_sha256"] == digest(dict(argument_id=key, view=self.view(self.session(role))))
                        for role, receipt in receipts.items()),
                        "Deliver the correction of the unsupported argument to each juror before advancing.")
        result = super()._act(session, role, kind, target, action)
        if kind == "elect_testimony":
            self.s["election_decision"] = action["decision"]
        if kind == "advance":
            releases = list(self.stage["release_documents"])
            if self.s["defendant_elected"]:
                releases.extend(self.rules["voluntary_testimony_documents"].get(self.stage["stage_id"], []))
            if releases:
                access = self.access.state
                access["disclosed"].extend(key for key in releases if key not in access["disclosed"])
                notice = dict(stage=self.stage["stage_id"], document_ids=releases, roles=sorted(COURT),
                              reason="authorized_stage_release", admission_effect="none")
                access["disclosure_events"].append(notice)
                self.emit("source_disclosure", JUDGE, notice)
        return result


class OrderEngine(SourceEngine):
    def __init__(self, world, state, journal, **kwargs):
        pin = world.registration
        require(sha256((world.case / pin["extension"]).read_bytes()).hexdigest() == pin["extension_sha256"],
                "The registered case extension fingerprint does not match.")
        super().__init__(world, state, journal, **kwargs)
        restored = self.court.s
        self.court = OrderCourt(world.case)
        if state.d.get("case_extension"):
            self.court.s = restored
            self.court.rebind()

    def configure_profile(self, profile):
        super().configure_profile(profile)
        previous = self.trial
        self.trial = Trial(self)
        for key in ("documents", "laws", "history", "rejections"):
            setattr(self.trial, key, getattr(previous, key))
