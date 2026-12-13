"""069 courtroom rules using the shared source-service, journal and grading entry."""

from copy import deepcopy
from hashlib import sha256

from ..case032.primitives import digest
from ..case_service_v1.access import require
from ..case_service_v1.court import COURT, DEF, JUDGE, PRO, Court
from ..case_service_v1.engine import SourceEngine
from .trial import COURT_ONLY_DOCUMENTS, FourRoundTrial


COUNT = "C01"
MOTION_STAGE = {"MO_FIRST_REST": "r2_state_rest", "MO_BOOK_SCOPE": "r3_defense", "MO_FINAL_REST": "r4_final_rest"}
DOCUMENTARY = {"S2": ("r2_state_rest", ("M02", "M10"), ("F03", "F04"), "documentary_reproduction"),
               "LETTER_AND_AFFIDAVIT": ("r2_foundation", ("M07", "M09"), (), "proffer_only")}
EXCLUDED_FROM_MERITS = {"F35", "F36"}
# A follow-up opinion about "the stone" requires an admitted identification of the exhibit.
# F57 supplies the jeweler's direct S1 identification. F15 supplies the professor's own.
IDENTIFICATION_BASES = ({"F30"}, {"F57", "F58"}, {"F16"}, {"F15", "F18"}, {"F57", "F18"})


def rest_proof_routes(offers, decisions):
    facts = {fact for key, row in offers.items() if decisions.get(key) == "admitted"
             and row["actor"] == PRO and row["charge_id"] == COUNT
             and row["phase"] == "merits" and row["use"] == "reported_account" for fact in row["fact_ids"]}
    if not any(group <= facts for group in IDENTIFICATION_BASES):
        return ()
    routes = []
    if "F22" in facts:
        routes.append("direct_sale_account")
    if {"F28", "F29"} <= facts and facts.intersection({"F07", "F33"}):
        routes.append("display_and_purchase_accounts")
    return tuple(routes)


class FourRoundCourt(Court):
    authorized_election = None

    def allowed(self, role):
        actions = super().allowed(role)
        stage = self.stage["stage_id"]
        actions.discard("elect_testimony")
        if role == DEF and stage == "r3_choice" and "election_decision" not in self.s:
            actions.add("elect_testimony")
        if role == PRO and stage in {row[0] for row in DOCUMENTARY.values()}:
            actions.add("tender_documentary")
        if role == JUDGE and stage == "r3_defense" and stage not in self.s["closures"]:
            actions.update(("examine", "offer_exhibit"))
        if role in self.jurors and self.stage["kind"] == "opening":
            actions.add("acknowledge_argument")
        return actions

    def jury_arguments(self):
        return [
            dict(argument_id=key, actor=row["actor"], kind=row["kind"], charge_id=row["charge_id"],
                 text=row["text"] if row["decision"] == "deliver" else None, correction=row.get("correction"),
                 documents=row["documents"], law_ids=row["law_ids"])
            for key, row in self.s["arguments"].items() if row["decision"] in {"deliver", "exclude"}
        ]

    def view(self, session):
        view = super().view(session)
        role = self.access.actor(session)
        if role in COURT:
            if not self.s["defendant_elected"]:
                view["witness_catalog"] = [row for row in view["witness_catalog"] if row["role_id"] != "R_SELLER"]
            view["motion_catalog"] = [
                {"motion_id": key, "title": row["title"], "documents": row["requires_read"], "legal_ids": row["legal_ids"]}
                for key, row in self.motion_rules.items() if MOTION_STAGE[key] == self.stage["stage_id"]
            ]
            if self.stage["kind"] == "instructions":
                view["instruction_catalog"] = deepcopy(self.instructions)
        if role in self.jurors:
            view["charges"] = deepcopy(self.manifest["charges"])
        return view

    def documentary(self, role, target, action):
        require(target in DOCUMENTARY, "Use the identified record or proffer.")
        phase, documents, facts, use = DOCUMENTARY[target]
        require(role == PRO and self.stage["stage_id"] == phase and action.get("charge_id") == COUNT,
                "This documentary route has a different actor, charge or phase.")
        require(not any(row.get("documentary_id") == target for row in self.s["offers"].values()),
                "This documentary submission is already on the record.")
        self.cite(role, action, documents)
        key = self.identifier("OF", "offers")
        self.s["offers"][key] = dict(actor=role, exam_id=None, witness="recorded_documentary_item", fact_ids=list(facts),
            documents=list(documents), charge_id=COUNT, use=use, phase="merits" if facts else "hearing",
            decision=None, stage=phase, reason=action["reason"], documentary_id=target)
        return dict(offer_id=key, documentary_id=target, charge_id=COUNT, purpose=use, fact_ids=list(facts), status="pending")

    def _act(self, session, role, kind, target, action):
        stage = self.stage["stage_id"]
        if kind == "tender_documentary":
            return self.documentary(role, target, action)
        if kind == "elect_testimony":
            require(role == DEF and stage == "r3_choice" and action.get("decision") == self.authorized_election,
                    "A directly recorded voluntary choice is required.")
        if kind == "file_motion":
            require(role == DEF and MOTION_STAGE.get(target) == stage and action.get("charge_id") == COUNT,
                    "Use the published motion for this count and current phase.")
        if kind == "rule_motion":
            motion = self.s["motions"].get(target, {})
            if motion.get("target") in {"MO_FIRST_REST", "MO_FINAL_REST"}:
                self.require_rest_proof()
                require(action.get("decision") == "deny",
                        "The admitted merits proof supports submitting the charge on this record.")
            if motion.get("target") == "MO_BOOK_SCOPE":
                require(action.get("decision") in {"deny", "grant_limited"},
                        "Only the identified comparison can be considered within its proper foundation.")
        if kind == "rule_evidence":
            offer = self.s["offers"].get(target, {})
            if offer.get("documentary_id") == "LETTER_AND_AFFIDAVIT" or set(offer.get("fact_ids", ())) & EXCLUDED_FROM_MERITS:
                require(action.get("decision") == "excluded", "A reported foundation or unproduced private item supplies no merits evidence.")
            if offer.get("documentary_id") == "S2" or set(offer.get("fact_ids", ())) & {"F22", "F16"}:
                require(action.get("decision") == "admitted", "Respect the documented admission within the recorded purpose.")
        if kind == "rule_objection":
            objection = self.s["objections"].get(target, {})
            addressed = objection.get("target")
            offer = self.s["offers"].get(addressed, self.s["exams"].get(addressed, {}))
            proffer = offer.get("documentary_id")
            if proffer == "S2" or set(offer.get("fact_ids", ())) & {"F22", "F16"}:
                require(action.get("decision") == "overruled", "Preserve the documented reproduction and its limited use.")
            if proffer == "LETTER_AND_AFFIDAVIT":
                require(action.get("decision") == "sustained", "The offered writings have no available foundation for merits use.")
        if kind == "rule_argument":
            submitted = self.s["arguments"].get(target, {})
            if submitted.get("kind") == "closing" and set(submitted["documents"]) & COURT_ONLY_DOCUMENTS:
                require(action.get("decision") == "exclude", "Court-only proffer materials cannot support a jury closing.")
        if kind in {"examine", "offer_exhibit"}:
            facts = action.get("fact_ids", ())
            group = {"F10", "F11"}
            require(not group.intersection(facts) or group <= set(facts), "Keep both parts of the recalled answer together.")
        if kind == "rule_instruction" and action.get("decision") == "withdraw":
            item = self.s["instruction_requests"].get(target, {})
            require(item.get("instruction_id") not in self.rules["required_directions"],
                    "The current burden and scope directions must remain operative.")
        if kind == "advance" and stage == "r3_choice":
            require(self.s.get("election_decision") in {"testify", "decline"}, "Record the voluntary election before defense evidence.")
        if (kind == "advance" and stage == "r2_state_rest") or kind == "close_evidence":
            self.require_rest_proof()
        if kind == "finalize_verdict":
            require(set(self.s["votes"]) == self.jurors, "All twelve private ballots are required.")
        answer = super()._act(session, role, kind, target, action)
        if kind == "elect_testimony":
            self.s["election_decision"] = action["decision"]
        if kind == "advance":
            self.release_stage_sources()
        return answer

    def require_rest_proof(self):
        offers = self.s["offers"]
        routes = rest_proof_routes(offers, {key: row["decision"] for key, row in offers.items()})
        require(routes, "The verified sale and identification record lacks a required merits basis at this rest.")
        return routes

    def release_stage_sources(self):
        stage = self.stage["stage_id"]
        documents = list(self.stage["release_documents"])
        if self.s["defendant_elected"]:
            documents.extend(self.rules["voluntary_testimony_documents"].get(stage, ()))
        if documents:
            state = self.access.state
            state["disclosed"].extend(key for key in documents if key not in state["disclosed"])
            result = dict(stage=stage, document_ids=documents, roles=sorted(COURT), admission_effect="none")
            state["disclosure_events"].append(result)
            self.emit("source_disclosure", JUDGE, result)


class FourRoundEngine(SourceEngine):
    def __init__(self, world, state, journal, **kwargs):
        pin = world.registration
        require(sha256((world.case / pin["extension"]).read_bytes()).hexdigest() == pin["extension_sha256"],
                "The registered case extension fingerprint does not match.")
        super().__init__(world, state, journal, **kwargs)
        restored = self.court.s
        self.court = FourRoundCourt(world.case)
        if state.d.get("case_extension"):
            self.court.s = restored
            self.court.rebind()

    def configure_profile(self, profile):
        super().configure_profile(profile)
        previous = self.trial
        self.trial = FourRoundTrial(self)
        for key in ("documents", "laws", "history", "rejections"):
            setattr(self.trial, key, getattr(previous, key))
