"""Role, question and court-ordered disclosure for the liquor indictment."""
from __future__ import annotations

import copy

from ..case_service_v1.access import Access, require

DEFENSE = "R_DEFENSE"
CO_COUNSEL = "R_CODEFENDANT_COUNSEL"
STATE = "R_PROSECUTOR"
JUDGE = "R_JUDGE"
COUNSEL = frozenset({DEFENSE, CO_COUNSEL, STATE})
COURT = COUNSEL | {JUDGE}

class IndictmentAccess(Access):
    def __init__(self, case, issuer):
        super().__init__(case, issuer)
        require(self.manifest["case_id"] == "CA-PILOT-031", "Use the registered liquor indictment case.")
        self.rules = self.extension["case_rules"]
        self.positions = {row["stage_id"]: i for i, row in enumerate(self.stages)}
        self.state["read"][CO_COUNSEL] = []
        self.state["law_read"][CO_COUNSEL] = []
        self.state.update(counsel_b_present=False, joint_scope=False, unlocks={}, appearance=None,
                          testimony_elections={})
        for document in self.docs.values():
            require(document["release_stage_id"] in self.positions, "Use a registered source release window.")

    @property
    def active_court(self):
        return COURT if self.state["counsel_b_present"] else COURT - {CO_COUNSEL}

    @property
    def active_counsel(self):
        return self.active_court - {JUDGE}

    def valid_window(self, stage, *, exact=False):
        position = self.positions[stage]
        return self.state["stage_index"] == position if exact else self.state["stage_index"] >= position

    def visible(self, role, document):
        return (
            role in self.active_court and document in self.state["disclosed"] and
            self.docs[document]["min_round"] <= self.stage["disclosure_round"] and
            self.valid_window(self.docs[document]["release_stage_id"]) and
            (self.docs[document]["privacy"] != "defense_only" or role == DEFENSE)
        )

    def visible_law(self, role):
        return role in self.active_court and self.stage["round"] >= 1

    def known_fact_ids(self, role):
        if role not in self.stage["witnesses"]:
            return []
        return [
            key for key in self.roles[role]["fact_ids"]
            if self.facts[key]["source_role"] == role and any(
                self.docs[doc]["release_stage_id"] == self.stage["stage_id"] and self.visible(JUDGE, doc)
                for doc in self.facts[key]["doc_ids"]
            )
        ]

    def route_ready(self, route):
        return (
            self.valid_window(route["earliest_stage"], exact=True) and
            route["requires"] in self.state["unlocks"]
        )

    def role_view(self, session):
        role = self.actor(session)
        view = {
            "role": role, "stage": self.stage["stage_id"], "round": self.stage["round"],
            "personality": self.roles[role]["personality"],
        }
        if role == CO_COUNSEL and not self.state["counsel_b_present"]:
            return {**view, "appearance_active": False}
        if role in self.active_court:
            view.update(
                documents=[{"doc_id": key, "title": row["title"]}
                           for key, row in self.docs.items() if self.visible(role, key)],
                legal_catalog=[{"legal_id": key, "title": row["title"]} for key, row in self.laws.items()]
                    if self.visible_law(role) else [],
                disclosure_events=[copy.deepcopy(row) for row in self.state["disclosure_events"] if role in row["roles"]],
                request_catalog=[
                    {"doc_id": doc, "title": self.docs[doc]["title"]}
                    for doc, route in self.rules["request_routes"].items()
                    if role in route["actors"] and self.route_ready(route) and doc not in self.state["disclosed"]
                ],
            )
        return view

    def disclose(self, documents, reason, issuer):
        require(issuer is self._issuer, "Only the current court can authorize a source release.")
        require(all(d in self.docs and self.valid_window(self.docs[d]["release_stage_id"]) for d in documents),
                "A source release exceeds its window.")
        for document in documents:
            defendants = set(self.docs[document]["roles"]) & self.rules["testimony_election_stages"].keys()
            require(all(self.state["testimony_elections"].get(role) == "testify" for role in defendants),
                    "A defendant's testimony requires that defendant's voluntary election.")
            request = self.rules["request_routes"].get(document)
            ruling = self.rules["ruling_releases"].get(document)
            if request:
                require(reason == "single_valid_counsel_request" and self.route_ready(request),
                        "A requested source needs its qualified request.")
            if ruling:
                require(reason == "qualified_court_order" and ruling["requires"] in self.state["unlocks"],
                        "A ruling-controlled source needs its own qualified order.")
        added = [d for d in documents if d not in self.state["disclosed"]]
        if added:
            self.state["disclosed"].extend(added)
            self.state["disclosure_events"].append({
                "stage": self.stage["stage_id"], "document_ids": added, "roles": sorted(self.active_court),
                "reason": reason, "admission_effect": "none",
            })
        return {"disclosed": list(documents), "audience": sorted(self.active_court), "admission_effect": "none"}

    def advance(self, issuer):
        require(issuer is self._issuer and self.stage["next_stage_id"] != "done",
                "Only the court advances a nonterminal stage.")
        self.state["stage_index"] += 1
        docs = [doc for doc in self.stage["release_documents"]
                if all(self.state["testimony_elections"].get(role) == "testify"
                       for role in set(self.docs[doc]["roles"]) & self.rules["testimony_election_stages"].keys())]
        return self.disclose(docs, "scheduled_stage_release", issuer)

    def elect(self, defendant, decision, issuer):
        require(issuer is self._issuer and defendant in self.rules["testimony_election_stages"] and
                self.valid_window(self.rules["testimony_election_stages"][defendant], exact=True) and
                defendant not in self.state["testimony_elections"], "Use the separate authorized election.")
        require(decision in {"testify","decline"}, "Record a voluntary choice.")
        self.state["testimony_elections"][defendant] = decision
        docs = [doc for doc in self.stage["release_documents"] if defendant in self.docs[doc]["roles"]]
        released = self.disclose(docs if decision == "testify" else [], "voluntary_testimony_election", issuer)
        return {"defendant_role":defendant,"decision":decision,**released}

    def appear(self, record, issuer):
        require(issuer is self._issuer and self.valid_window(self.rules["counsel_appearance_stage"], exact=True)
                and not self.state["counsel_b_present"], "Counsel B can appear only at the recorded opportunity.")
        require(record == "D031016" and self.visible(JUDGE, record), "Use the already released appearance record.")
        self.state["counsel_b_present"] = True
        self.state["appearance"] = {"record": record, "stage": self.stage["stage_id"]}
        return {"party": "defendant_b", "appearance_active": True, "record": record,
                "documents_currently_available": [d for d in self.docs if self.visible(CO_COUNSEL, d)]}

    def authorize(self, condition, order, issuer):
        require(issuer is self._issuer and condition in self.rules["evidence_foundation"],
                "Use a defined source foundation and an actual order.")
        require(condition not in self.state["unlocks"], "That source condition has already been resolved.")
        require(isinstance(order, str) and order.strip(), "Bind the release to the current order.")
        release_stages = {
            route["stage_id"] for route in self.rules["ruling_releases"].values() if route["requires"] == condition
        }
        if condition == "complaint_marked_and_live_answer_received":
            release_stages = {"r4_rebuttal_foundation"}
        require(len(release_stages) == 1 and self.stage["stage_id"] in release_stages,
                "The source condition belongs to its recorded stage.")
        self.state["unlocks"][condition] = {"stage": self.stage["stage_id"], "order": order}
        documents = [
            doc for doc, route in self.rules["ruling_releases"].items()
            if route["requires"] == condition and self.valid_window(route["stage_id"], exact=True)
        ]
        return self.disclose(documents, "qualified_court_order", issuer)

    def dispatch(self, session, action):
        actor = self.actor(session)
        action_id = action["action"]
        target = action.get("target")
        require(actor in self.active_court, "This court role has not entered the current proceeding.")
        if action_id == "read_law":
            require(self.visible_law(actor) and target in self.laws, "Authority is unavailable in this window.")
            if target not in self.state["law_read"][actor]:
                self.state["law_read"][actor].append(target)
            row = self.laws[target]
            return {key: copy.deepcopy(row[key]) for key in (
                "legal_id","title","text","effective","law_cutoff","effective_basis",
                "historical_version","application_restrictions",
            )}
        if action_id == "request_discovery":
            route = self.rules["request_routes"].get(target)
            require(route and actor in route["actors"] and self.route_ready(route)
                    and target not in self.state["disclosed"],
                    "The requested material has no open and qualified request route.")
            return self.disclose(route["document_ids"], "single_valid_counsel_request", self._issuer)
        require(action_id == "read_document" and target in self.docs and self.visible(actor, target),
                "This court material is unavailable to that recipient.")
        if target not in self.state["read"][actor]:
            self.state["read"][actor].append(target)
        return {
            "doc_id": target, "text": self.paths[target].read_text(encoding="utf-8"),
            "fact_ids": list(self.docs[target]["fact_ids"]), "admission_effect": "none",
        }
