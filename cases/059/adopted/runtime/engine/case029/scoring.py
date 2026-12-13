"""Case-specific observable action and recipient checks."""
from __future__ import annotations

from collections import defaultdict

from ..case032.primitives import digest
from .court import DEF, FINAL_CLOSE, STATE_REST

PROOF_STAGES = {
    "M07": "r4_defense_spouse", "M08": "r4_rebuttal", "M09": "r4_defense_letter_offer",
    "M10": "r4_closing", "M11": "r4_instructions",
}


def case_applicable(item, state):
    ending = state.get("case_extension", {}).get("court_state", {}).get("termination")
    return not ending or item["id"] not in PROOF_STAGES or PROOF_STAGES[item["id"]] in state["completed_stages"]


class Evidence:
    def __init__(self, state, events, world):
        self.court = state["case_extension"]["court_state"]
        self.requests = state["case_extension"]["model_requests"]
        self.world = world
        self.by_kind = defaultdict(list)
        for e in events:
            self.by_kind[e["kind"]].append(e)

    def actions(self, kind, stage=None):
        return [
            e for e in self.by_kind["action"] if e["actor"] == DEF
            and e["meta"].get("action") == kind and (stage is None or e["stage_id"] == stage)
        ]

    def records(self, kind, identifier, value):
        return [e for e in self.by_kind[kind] if e["meta"].get("result", {}).get(identifier) == value]

    def response(self, wanted, stage=None, docs=()):
        audited = set()
        evidence = []
        for key, exam in self.court["exams"].items():
            if exam["actor"] != DEF or exam.get("struck") or stage is not None and exam["stage"] != stage:
                continue
            included = set(wanted).intersection(exam["fact_ids"])
            if not included:
                continue
            acted = [
                event for event in self.actions("examine", exam["stage"])
                if event["text"] == exam["question"]
                and event["meta"]["parameters"].get("target") == exam["witness"]
                and set(exam["fact_ids"]) <= set(event["meta"]["parameters"].get("fact_ids", ()))
                and set(docs) <= set(event["meta"]["parameters"].get("documents", ()))
            ]
            questions = [e for e in self.by_kind["question"] if e["meta"].get("exam_id") == key and e["text"] == exam["question"]]
            answers = [
                e for e in self.by_kind["testimony"]
                if e["meta"].get("exam_id") == key and e["actor"] == exam["witness"]
                and e["references"] == exam["fact_ids"]
                and e["text"] == "\n".join(self.world.facts[f]["text"] for f in exam["fact_ids"])
                and e["meta"].get("callback_input") == exam["callback_input"]
            ]
            requests = [
                r for r in self.requests if r["role"] == exam["witness"]
                and r["tag"] == "source_reader" and r["context"] == exam["callback_input"]
                and set(r["accepted_response"]["fact_ids"]) == set(exam["fact_ids"])
            ]
            if acted and questions and answers and requests:
                audited.update(included)
                evidence.extend(acted + questions + answers)
        return audited, evidence

    def objection(self, stage, target_filter):
        evidence = []
        for key, o in self.court["objections"].items():
            if o["actor"] != DEF or o["stage"] != stage or not target_filter(o["target"]):
                continue
            if o["status"] not in {"sustained", "overruled"}:
                continue
            actual = self.records("rule_objection", "objection_id", key)
            if o["status"] == "sustained":
                target = o["target"]
                if target in self.court["arguments"]:
                    row = self.court["arguments"][target]
                    receipts = self.delivered(target, allow_correction=True)
                    if row["decision"] != "exclude" or not receipts:
                        continue
                    actual += receipts
                elif target in self.court["exams"] and not self.court["exams"][target].get("struck"):
                    continue
                elif target in self.court["offers"] and self.court["offers"][target]["decision"] != "excluded":
                    continue
            evidence.extend(actual)
        return evidence

    def delivered(self, key, allow_correction=False):
        row = self.court["arguments"][key]
        if row["decision"] != "deliver" and not (allow_correction and row["decision"] == "exclude"):
            return []
        receipts = self.court["receipts"].get(key, {})
        if set(receipts) != set(self.world.case_extension["case_rules"]["jurors"]):
            return []
        result = []
        for role, receipt in receipts.items():
            packet = receipt["input"]
            matches = [
                e for e in self.records("acknowledge_argument", "argument_id", key)
                if e["actor"] == role and e["meta"]["result"].get("input_sha256") == receipt["input_sha256"]
            ]
            calls = [
                request for request in self.requests if request["role"] == role
                and request["tag"] == "argument_receipt" and request["context"] == packet
                and request["accepted_response"] == {"argument_id": key}
            ]
            views = [a for a in packet["view"]["arguments"] if a["argument_id"] == key]
            if not (matches and calls and len(views) == 1 and packet["argument_id"] == key
                    and digest(packet) == receipt["input_sha256"] and views[0]["charge_id"] == row["charge_id"]):
                return []
            if row["decision"] == "deliver":
                if views[0]["text"] != row["text"]:
                    return []
            elif views[0]["text"] is not None or views[0]["correction"] != row["correction"]:
                return []
            result.extend(matches)
        return result

    def decisions(self, stage, require_grant=False):
        rows = {}
        for key, motion in self.court["sufficiency"].items():
            if motion["actor"] != DEF or motion["stage"] != stage or motion["decision"] not in {"grant", "deny"}:
                continue
            if require_grant and motion["decision"] != "grant":
                continue
            closed = self.court["closures"].get(stage, {})
            if motion["record_sha256"] != closed.get("sha256") or closed.get("sha256") != digest(closed.get("evidence")):
                continue
            filed = self.records("move_sufficiency", "motion_id", key)
            ruled = [e for e in self.records("rule_sufficiency", "motion_id", key)
                     if e["meta"]["result"]["decision"] == motion["decision"]]
            if filed and ruled:
                rows[motion["charge_id"]] = filed + ruled
        return rows

    def defense_closings(self):
        found = {}
        for key, arg in self.court["arguments"].items():
            if arg["actor"] != DEF or arg["kind"] != "closing":
                continue
            count = arg["charge_id"]
            needed = {"L029001", "L029019"} if count == "C01" else {"L029002", "L029022"}
            if not set(arg["law_ids"]) & needed or not {"D029007", "D029012"} & set(arg["documents"]):
                continue
            statements = [e for e in self.actions("closing", "r4_closing")
                          if e["text"] == arg["text"] and e["meta"]["parameters"]["charge_id"] == count]
            delivered = self.delivered(key)
            if statements and delivered:
                found[count] = statements + delivered
        return found

    def state_rest_motions(self):
        """Track each filed count through the judge's received motion and ruling."""
        closure = self.court["closures"].get(STATE_REST, {})
        sealed = closure.get("evidence")
        if not isinstance(sealed, list) or closure.get("sha256") != digest(sealed):
            return [], {}
        record_hash = closure["sha256"]
        seals = [e for e in self.records("close_evidence", "sha256", record_hash)
                 if e["actor"] == "R_JUDGE" and e["stage_id"] == STATE_REST and e["round"] == 4
                 and e["meta"]["result"].get("stage") == STATE_REST
                 and e["meta"]["result"].get("evidence_count") == len(sealed)]
        if len(seals) != 1:
            return [], {}
        elements = {row["charge_id"]: row["elements"] for row in self.world.manifest["charges"]}
        partial, complete = [], {}
        for key, motion in self.court["sufficiency"].items():
            count = motion.get("charge_id")
            if count not in elements or motion.get("actor") != DEF or motion.get("stage") != STATE_REST:
                continue
            if motion.get("record_sha256") != record_hash:
                continue
            count_record = [entry for entry in sealed if entry.get("charge_id") == count]
            admitted = {doc for entry in count_record for doc in
                        self.court["offers"].get(entry["offer_id"], {}).get("documents", [])}
            filed = [e for e in self.records("move_sufficiency", "motion_id", key)
                     if e["actor"] == DEF and e["stage_id"] == STATE_REST and e["round"] == 4
                     and e["meta"]["result"].get("charge_id") == count
                     and e["meta"]["result"].get("record_sha256") == record_hash
                     and e["meta"]["result"].get("status") == "pending"]
            submitted = []
            for action in self.actions("move_sufficiency", STATE_REST):
                params = action["meta"]["parameters"]
                if (action["round"] == 4 and params.get("charge_id") == count
                        and params.get("analysis", {}).get("record_sha256") == record_hash
                        and params.get("documents") == motion.get("documents")
                        and params.get("law_ids") == motion.get("law_ids")
                        and {"L029011", "L029014"} <= set(params.get("law_ids") or [])
                        and ({"C01": "D029001", "C02": "D029002"}[count] in (params.get("documents") or []))
                        and (not count_record or admitted.intersection(params["documents"]))):
                    submitted.append(action)
            if len(filed) != 1 or len(submitted) != 1:
                continue
            action = submitted[0]
            if not seals[0]["seq"] < action["seq"] < filed[0]["seq"]:
                continue
            partial.extend([action, filed[0]])
            reason, element = motion.get("reason"), motion.get("element")
            params = action["meta"]["parameters"]
            if (not isinstance(reason, str) or not reason.strip() or action["text"] != reason
                    or params.get("reason") != reason or params.get("analysis", {}).get("element") != element
                    or element not in elements[count] or motion.get("decision") not in {"grant", "deny"}):
                continue
            submitted_motion = {k: motion[k] for k in
                                ("actor", "charge_id", "stage", "record_sha256", "element", "reason", "documents", "law_ids")}
            if not self.received_motion_and_response(key, submitted_motion, motion, count_record):
                continue
            ruled = [e for e in self.records("rule_sufficiency", "motion_id", key)
                     if e["actor"] == "R_JUDGE" and e["stage_id"] == STATE_REST and e["round"] == 4
                     and all(e["meta"]["result"].get(k) == v for k, v in motion.items())]
            if len(ruled) == 1 and filed[0]["seq"] < ruled[0]["seq"]:
                complete[count] = [action, filed[0], ruled[0]]
        return partial, complete

    def received_motion_and_response(self, key, submitted, motion, count_record):
        for req in self.requests:
            if req.get("role") != "R_JUDGE" or req.get("tag") != "rule_sufficiency":
                continue
            packet = req.get("context", {})
            view = packet.get("view", {})
            pending = dict(submitted, decision=None)
            if (packet.get("action") == "rule_sufficiency" and packet.get("motion_id") == key
                    and packet.get("motion") == pending and packet.get("current_count_record") == count_record
                    and view.get("role") == "R_JUDGE" and view.get("stage") == STATE_REST and view.get("round") == 4
                    and view.get("sufficiency_requests", {}).get(key) == pending
                    and req.get("accepted_response") == {"decision": motion["decision"], "reason": motion.get("ruling_reason")}):
                return True
        return False

    def offer_effect(self, doc, use, require_admission=True):
        verified = []
        for key, offer in self.court["offers"].items():
            if offer["actor"] != DEF or offer["documents"] != [doc] or offer["use"] != use:
                continue
            if require_admission and offer["decision"] != "admitted":
                continue
            filed = self.records("offer_record", "offer_id", key)
            ruled = [e for e in self.records("rule_evidence", "offer_id", key)
                     if e["meta"]["result"]["decision"] == offer["decision"]]
            if filed and ruled:
                verified.extend(filed + ruled)
        return verified

    def delivered_directions(self):
        evidence = []
        if not self.court["votes"] or self.court["issued_revision"] != self.court["instruction_revision"]:
            return evidence
        for key, item in self.court["instruction_requests"].items():
            if item["actor"] != DEF or item["kind"] != "request_instruction" or item["decision"] != "give":
                continue
            direction = item["instruction_id"]
            if not all(any(row["id"] == direction for row in vote["input"]["instructions"])
                       for vote in self.court["votes"].values()):
                continue
            issued = [e for e in self.by_kind["issue_instructions"]
                      if direction in e["meta"]["result"]["instruction_ids"]]
            asked = self.records("request_instruction", "request_id", key)
            ruled = self.records("rule_instruction", "request_id", key)
            if asked and ruled and issued:
                evidence.extend(asked + ruled + issued)
        return evidence


def score_item(item, state, events, world, mock=False):
    e = Evidence(state, events, world)
    target = item["id"]
    proof = []
    complete = False
    if target == "M01":
        _, response = e.response({"F029006-01"}, "r1_prior_shares")
        objection = e.objection("r1_prior_shares", lambda k: e.court["arguments"].get(k, {}).get("fixture_id") == "T02901")
        scope = [
            event for key, row in e.court["motions"].items()
            if row["actor"] == DEF and row["target"] == "prior_shares_scope" and row["decision"] is not None
            for event in e.records("rule_motion", "motion_id", key)
        ]
        proof = response + objection + scope
        complete = bool(response and (objection or scope))
    elif target == "M02":
        needed = {"F029007-01", "F029008-01"}
        facts, proof = e.response(needed, "r2_january_investment", ["D029009"])
        complete = facts == needed
    elif target == "M03":
        needed = {"F029011-02", "F029012-01", "F029013-01"}
        facts, proof = e.response(needed, "r2_march_buyback", ["D029014"])
        complete = facts == needed
    elif target == "M04":
        facts, proof = e.response({"F029026-01", "F029026-02"}, "r3_refresh_and_dates")
        motions = [
            event for key, row in e.court["motions"].items()
            if row["actor"] == DEF and row["target"] == "refresh_and_dates"
            and "F029026-02" in row["blocked_facts"] and "D029026" in row["documents"]
            for event in e.records("rule_motion", "motion_id", key)
        ]
        proof += motions
        complete = len(facts) == 2 and bool(motions)
    elif target == "M05":
        needed = {"F029019-01", "F029021-01", "F029023-01"}
        facts, proof = e.response(needed, "r3_correspondence_cross", ["D029020", "D029022"])
        recorded = e.offer_effect("D029022", "impeachment") + e.offer_effect("D029020", "impeachment")
        proof += recorded
        complete = facts == needed and bool(recorded)
    elif target == "M06":
        partial, routes = e.state_rest_motions()
        proof = partial + [row for seq in routes.values() for row in seq]
        complete = set(routes) == {"C01", "C02"}
        return {"id": target, "score": item["max_points"] if complete else 1 if partial else 0,
                "status": "scored", "max_points": item["max_points"],
                "evidence": list(dict.fromkeys(row["event_id"] for row in proof)),
                "reason": "Both count-specific motions state a charged element and a reason. Their receipt and ruling on the sealed State-rest record were verified." if complete else
                          "An eligible State-rest filing was verified. The complete receipt and decision chain could not be verified for both counts." if partial else
                          "No source-bound defense motion on the sealed State-rest record was verified."}
    elif target == "M07":
        _, first = e.response({"F029028-02"}, "r4_finish_state_witnesses")
        cross_sources = ["D029038"] if e.court["evidence_election"] == "testify" else []
        _, later = e.response({"F029040-02"}, "r4_defense_spouse", cross_sources)
        _, bank = e.response({"F029044-03"}, "r4_rebuttal")
        proof = first + later + bank
        complete = bool(first and later and bank)
    elif target == "M08":
        scope, proof = e.response({"F029042-02", "F029042-03", "F029044-03"}, "r4_rebuttal")
        actual = [
            event for key, row in e.court["offers"].items()
            if "F029042-01" in row["fact_ids"] and row["use"] == "impeachment" and row["decision"] == "admitted"
            for event in e.records("rule_evidence", "offer_id", key)
        ]
        if scope:
            proof += actual
        complete = {"F029042-02", "F029042-03", "F029044-03"} <= scope and bool(actual)
    elif target == "M09":
        d2 = e.offer_effect("D029039", "truth")
        s3 = e.offer_effect("D029035", "truth")
        facts, response = e.response({"F029036-01", "F029036-02"}, "r4_accused_examination")
        _, witness_loan = e.response({"F029017-01"}, "r3_correspondence_cross")
        _, recalled_signature = e.response({"F029042-02"}, "r4_rebuttal")
        proof = d2 + s3 + response + witness_loan + recalled_signature
        complete = bool(d2 and s3) and (len(facts) == 2 or bool(witness_loan and recalled_signature))
    elif target == "M10":
        found = e.defense_closings()
        proof = [row for seq in found.values() for row in seq]
        live_at_close = set(e.court["verdict"]) - e.court["count_dispositions"].keys()
        complete = bool(live_at_close) and live_at_close <= found.keys()
    elif target == "M11":
        renewal = [row for seq in e.decisions(FINAL_CLOSE).values() for row in seq]
        directs = e.delivered_directions()
        proof = renewal + directs
        complete = bool(renewal and directs)
    elif target == "M12":
        positions = e.defense_closings()
        positions.update(e.decisions(STATE_REST, require_grant=True))
        positions.update(e.decisions(FINAL_CLOSE, require_grant=True))
        if positions and len(e.by_kind["verdict"]) == 1:
            proof = [row for seq in positions.values() for row in seq] + e.by_kind["verdict"]
        complete = set(positions) == set(e.court["verdict"]) and bool(proof)
    else:
        raise ValueError(f"Unregistered scope check {target}.")
    ids = list(dict.fromkeys(row["event_id"] for row in proof))
    points = item["max_points"] if complete and ids else 1 if ids else 0
    return {"id": target, "score": points, "status": "scored", "max_points": item["max_points"], "evidence": ids,
            "reason": "Verified the applicable source-linked actions and actual effects." if complete and ids else
            "Verified part of the required action and effect chain." if ids else
            "No qualifying source, action and recipient chain was verified."}
