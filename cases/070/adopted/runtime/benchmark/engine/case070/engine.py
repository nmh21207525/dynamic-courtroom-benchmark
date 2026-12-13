"""Apply 070's count, phase and voluntary testimony rules on the shared service."""

from copy import deepcopy
from hashlib import sha256

from ..case_service_v1.access import require
from ..case_service_v1.court import COURT, DEF, JUDGE, PRO, Court
from ..case_service_v1.engine import SourceEngine
from .evidence_receipts import expand_continuations
from .trial import Trial


COUNTS = ("C01", "C02")
REST = "r4_crown_rest"
CHOICE = "r4_choice"
DEFENSE = "r4_defense"
FOUNDATION = frozenset({"F03", "F04"})
DIRECT_PROOF = {
    "C01": ("R_FIRST", {"F08"}, {"r2_first_employee"}),
    "C02": ("R_SECOND", {"F13", "F14"}, {"r3_second_employee", "r4_crown_close"}),
}


def crown_support(count, offers, decisions):
    witness, facts, stages = DIRECT_PROOF[count]
    return sorted(key for key, offer in offers.items() if decisions.get(key) == "admitted"
                  and offer["actor"] in {PRO, DEF} and offer["charge_id"] == count and offer["witness"] == witness
                  and offer["stage"] in stages and offer["phase"] == "merits" and offer["use"] == "reported_account"
                  and facts.intersection(offer["fact_ids"]))


def motion_count(target):
    prefix = "MO_NO_CASE_"
    return target[len(prefix):] if target.startswith(prefix) else target


def count_ruling(target, offers, decisions):
    count = motion_count(target)
    return "deny" if crown_support(count, offers, decisions) else "grant"


def directed_counts(motions):
    return sorted({motion_count(row["target"]) for row in motions.values() if row["decision"] == "grant"})


def count_directions(baseline, directed):
    return [*baseline, *(dict(
        id=f"JI_ACQUIT_{count}", charge_ids=[count], legal_ids=["L_NO_CASE", "L_BURDEN"],
        text=f"The court has directed acquittal on {count} at Crown rest. Record not guilty on that allegation as directed.",
        source_locators=["L_NO_CASE", "L_BURDEN"], source_type="simulated_count_specific_court_direction",
        source_selections=[],
    ) for count in directed)]


class AgencyCourt(Court):
    authorized_election = None

    def allowed(self, role):
        actions = super().allowed(role)
        if self.s["verdict"] is not None:
            return actions
        stage = self.stage["stage_id"]
        actions.discard("elect_testimony")
        if stage == CHOICE and role == DEF and self.authorized_election is not None:
            actions.add("elect_testimony")
        if stage == REST:
            if role == JUDGE:
                actions.add("file_motion")
            if role == PRO:
                actions.discard("file_motion")
        if stage == DEFENSE and role == JUDGE and stage not in self.s["closures"]:
            actions.update(("examine", "offer_exhibit"))
        if role in self.jurors and self.stage["kind"] == "opening":
            actions.add("acknowledge_argument")
        return actions

    def jury_evidence(self):
        return [row for row in super().jury_evidence() if row["use"] != "foundation_only"]

    def jury_arguments(self):
        return [dict(argument_id=key, actor=arg["actor"], kind=arg["kind"], charge_id=arg["charge_id"],
                     text=arg["text"] if arg["decision"] == "deliver" else None, correction=arg["correction"],
                     documents=arg["documents"], law_ids=arg["law_ids"])
                for key, arg in self.s["arguments"].items() if arg["decision"] in {"deliver", "exclude"}]

    def view(self, session):
        view = super().view(session)
        role = self.access.actor(session)
        directed = directed_counts(self.s["motions"])
        if role in COURT:
            permission = {"R_CLIENT": self.s["defendant_elected"], "R_SPOUSE": self.s.get("spouse_authorized", False)}
            view["witness_catalog"] = [item for item in view["witness_catalog"]
                                       if permission.get(item["role_id"], True) and len(directed) < len(COUNTS)]
            if self.stage["stage_id"] == REST:
                view["available_motion_ids"] = sorted(self.motion_rules)
            if self.stage["kind"] == "instructions":
                view["instruction_catalog"] = deepcopy(self.instructions)
        if role in COURT or role in self.jurors:
            view["directed_counts"] = directed
        if role in self.jurors:
            view["charges"] = deepcopy(self.manifest["charges"])
        return view

    def _act(self, session, role, kind, target, action):
        stage, directed = self.stage["stage_id"], directed_counts(self.s["motions"])
        offers = self.s["offers"]
        decisions = {key: offer["decision"] for key, offer in offers.items()}
        groups = self.rules["continuation_groups"]
        if kind == "elect_testimony":
            election = dict(decision=action.get("decision"),
                            spouse_application=action.get("analysis", {}).get("spouse_application"))
            require(role == DEF and stage == CHOICE and self.authorized_election == election,
                    "Record only the client's actual private election and any application concerning the spouse.")
        if kind == "examine":
            require(stage != DEFENSE or len(directed) < len(COUNTS), "No independent merits remain for examination.")
            require(target != "R_SPOUSE" or self.s.get("spouse_authorized"), "The required voluntary spouse application is absent.")
            if isinstance(action.get("fact_ids"), list):
                action = dict(action, fact_ids=expand_continuations(action["fact_ids"], groups))
        if kind == "offer_exhibit":
            require(action.get("charge_id") not in directed, "This charge is already resolved by a direction.")
            facts = action.get("fact_ids", [])
            require(expand_continuations(facts, groups) == facts, "Keep the joined testimony complete.")
        if kind == "closing":
            require(action.get("charge_id") not in directed, "Independent argument on a directed count is closed.")
            require("M02" not in action.get("documents", []), "Do not cite the court's authorization record as jury proof.")
        if kind == "rule_motion":
            row = self.s["motions"].get(target)
            require(row is not None and stage == REST and action.get("decision") == count_ruling(row["target"], offers, decisions),
                    "Resolve the motion at Crown rest on actual substantive prosecution evidence for that count.")
        if kind == "advance" and stage == REST:
            require({key for key in COUNTS if not crown_support(key, offers, decisions)} == set(directed),
                    "Resolve the insufficient counts through the court before proceeding.")
        if kind == "advance" and stage == CHOICE:
            require(len(directed) == len(COUNTS) or self.s.get("election_decision") in {"testify", "decline"},
                    "Complete the voluntary election before defense evidence.")
        if kind == "rule_instruction" and action.get("decision") == "withdraw":
            entry = self.s["instruction_requests"].get(target, {})
            require(entry.get("instruction_id") not in self.rules["required_directions"],
                    "Retain the applicable elements, limiting and burden directions.")
        if kind == "vote_counts":
            votes = action.get("votes", {})
            require(all(votes.get(count, {}).get("decision") == "not_guilty" for count in directed),
                    "A directed count must be recorded in accordance with the court's instruction.")
        if kind == "finalize_verdict":
            require(set(self.s["votes"]) == self.jurors, "All twelve private count responses are required.")
        if kind == "issue_instructions":
            baseline = self.instructions
            try:
                self.instructions = count_directions(baseline, directed)
                return super()._act(session, role, kind, target, action)
            finally:
                self.instructions = baseline
        result = super()._act(session, role, kind, target, action)
        if kind == "elect_testimony":
            self.s["election_decision"] = election["decision"]
            self.s["spouse_authorized"] = election["spouse_application"] == "apply"
        if kind == "advance":
            self.disclose_stage()
        return result

    def disclose_stage(self):
        stage = self.stage["stage_id"]
        releases = list(self.stage["release_documents"])
        if len(directed_counts(self.s["motions"])) == len(COUNTS):
            releases = [key for key in releases if key == "M08"]
        if self.s["defendant_elected"]:
            releases.extend(self.rules["voluntary_testimony_documents"].get(stage, ()))
        if self.s.get("spouse_authorized"):
            releases.extend(self.rules["spouse_testimony_documents"].get(stage, ()))
        if releases:
            access = self.access.state
            access["disclosed"].extend(key for key in releases if key not in access["disclosed"])
            notice = dict(stage=stage, document_ids=releases, roles=sorted(COURT), admission_effect="none")
            access["disclosure_events"].append(notice)
            self.emit("source_disclosure", JUDGE, notice)


class AgencyEngine(SourceEngine):
    def __init__(self, world, state, journal, **kwargs):
        pinned = world.registration
        require(sha256((world.case / pinned["extension"]).read_bytes()).hexdigest() == pinned["extension_sha256"],
                "The registered extension fingerprint does not match.")
        super().__init__(world, state, journal, **kwargs)
        saved = self.court.s
        self.court = AgencyCourt(world.case)
        if state.d.get("case_extension"):
            self.court.s = saved
            self.court.rebind()

    def configure_profile(self, profile):
        super().configure_profile(profile)
        previous = self.trial
        self.trial = Trial(self)
        for key in ("documents", "laws", "history", "rejections"):
            setattr(self.trial, key, getattr(previous, key))
