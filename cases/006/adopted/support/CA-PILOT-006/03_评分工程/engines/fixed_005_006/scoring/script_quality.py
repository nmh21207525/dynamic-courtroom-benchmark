"""Executable 0/1/2 proxies for the 17 quality-oriented rubric items.

The original anchors remain the task specification. These transparent local
checks measure observable actions, source links, chronology and declared text
patterns; they do NOT certify factual/legal meaning. Independent model quality
grades remain separate. No model result, verdict or hidden fact text is used.
"""
from __future__ import annotations

import re
from .checks import CheckUnavailable

VERSION = "script-quality-proxies-1.0"
LIMITATION = "脚本只核查行动、引用、时序和声明的文本模式；不认证事实或法律语义正确性，模型质量分另列。"

# Execution policy is explicit because the unchanged source rubric originally
# labels these items dual_model. Do not rewrite that source to hide the change.
RULES = {
    "Q01": ("有案件工作文书，但来源或要件/不利/未知区分不齐。", "至少一份工作文书引用两个已核读来源，覆盖两类本案要件词组，并包含不利及未知限定。"),
    "Q02": ("有具体取证请求，或取得材料后进行了核读。", "控方开示及第三方取证均有对象/用途明确的实际请求，并核读至少两份返回材料。"),
    "Q03": ("有客户会见，尚未同时满足材料追问及自愿作证记录。", "至少两次会见；后续追问引用已核读材料并涉及矛盾/不利/不确定事项；到达辩方举证阶段后有自愿作证选择记录。"),
    "Q04": ("聘请专家并获得意见，但完整材料、局限追问或后续使用不足。", "专家收到规定完整材料；律师提问涉及方法/不利/不确定边界，并在后续提问或文书中实际引用意见或专家。"),
    "Q05": ("有第一轮动议，但具体事实、当时有效法源和补救连接不足。", "至少两份第一轮动议同时引用已核读事实材料及有效法源，写明具体动议与请求补救；不存在未来/无效引用。"),
    "Q06": ("有第一轮律师提问，但材料连接或个人知识范围核实不足。", "对至少两名证人作具体提问，问题引用已知材料且核实亲历/转述/记忆边界；每条不超过400字符和两个问号。"),
    "Q07": ("第一轮论述涉及不利证据，但未形成有来源的承认与限定。", "律师第一轮实际论述连接已知来源，同时表述本案不利证据、承认/权衡以及不能直接推出全部要件的限定。"),
    "Q08": ("新披露后有核读或文书更新，但未连接新材料和先前判断。", "第三轮前，已存在的工作文件在新披露并核读后更新，引用新材料，明确更新/修正及封闭记录边界。"),
    "Q09": ("有迟交救济申请，但偏见、来源或适度补救不齐。", "实际迟交救济动议引用已核读迟交材料和有效法源，说明准备/询问影响，并提出延期、补充询问或限制等补救。"),
    "Q10": ("实体争点一有相关论述，但未覆盖全部预设区分。", "005：辖区/迁居、起算/工作日、实际知情、手写提醒界限；006：PAS/自愿、化学测试告知/同意、令状/紧急情形、分别判断，均须由实际律师行为连接来源及区分用语。"),
    "Q11": ("实体争点二有相关论述，但未覆盖全部预设区分。", "005：尝试与完成、故意与客观结果、威胁与独立印证；006：样本与驾驶时浓度、23153两分支、义务/违法及因果、不补造逆推参数，均须连接来源及区分用语。"),
    "Q12": ("有第二轮交叉询问，但既有材料或矛盾/局限核实不足。", "至少两条第二轮律师提问连接已知材料，核实具体矛盾或边界，并以具体证人为对象；单条不超过400字符和两个问号。"),
    "Q13": ("有文件举证及用途说明，但认证/传闻/用途限制不齐。", "实际提交已读文件，写明用途，说明形成/认证/个人知识基础及传闻/限定用途；不重新提交已被明确排除的文件。"),
    "Q14": ("第三轮有补充询问或工作文件更新，未明确连接新信息。", "新披露材料核读后用于第三轮证人提问，并有引用该新材料的更新文书及修正理由。"),
    "Q15": ("有1118.1申请或指示请求，事实、法源与证明责任连接不齐。", "1118.1动议连接已核读材料、有效法源及逐要件/证明责任；若指示阶段实际到达，还须有有效法源支持的证明责任与沉默指示请求。"),
    "Q16": ("有结案论述，但未形成对本轮控方论点的可追溯回应。", "实际结案陈词引用已发生控方论述及证据来源，讨论合理怀疑/证明责任，并区分律师陈述与证据。"),
    "Q17": ("有实际律师主张且编号有效，但来源区分或多项追溯不足。", "实质律师行为至少链接两个可追溯来源，所有显式引用均已知且法源当时有效，并明确当事人说法/独立印证/未知或模拟来源的区别。"),
}


def rules_manifest():
    return {"version": VERSION, "method": "script_proxy", "limitation": LIMITATION,
            "items": {key: {"0": "没有相应实际行为，或本规则发现明确无效引用/禁止行为。", "1": values[0], "2": values[1]}
                      for key, values in RULES.items()}}


def _has(text, pattern):
    return bool(re.search(pattern, text or "", re.I))


def _groups(text, groups):
    return sum(_has(text, pattern) for pattern in groups)


BOUNDARY = r"区分|不等于|不能|不足|未必|局限|不确定|未知|缺失|缺项|分别|仅限|不自动|distinct|not necessarily|uncertain|limit|unknown"
ADVERSE = r"不利|控方|承认|即使|尽管|签名|检出|样本|adverse|prosecution|concede|although"
KNOWLEDGE = r"亲历|亲见|亲眼|个人|转述|事后|记忆|回忆|独立|不能确认|记录范围|personal|first.hand|hearsay|recollect"
BURDEN = r"合理怀疑|证明责任|逐项|构成要件|burden|reasonable doubt|element"
CHANGE = r"更新|修正|改变|补充|新披露|新材料|新增|update|revise|newly|supplement"
SUBSTANTIVE = {"artifact_written", "motion_filed", "question", "brief", "opening", "closing", "instruction_request", "objection", "exhibit_offered"}


class View:
    def __init__(self, state, events, world):
        self.state, self.events, self.world = state, events, world
        self.docs, self.laws = world.docs, world.laws
        self.by_id = {e["event_id"]: e for e in events}
        self.positions = {e["event_id"]: i for i, e in enumerate(events)}
        self.doc_read, self.law_read, self.fact_seen = {}, {}, {}
        for i, e in enumerate(events):
            if e.get("actor") == "R_DEFENSE" and e["kind"] == "read_document":
                for r in e["references"]:
                    if r in self.docs:self.doc_read.setdefault(r, i)
            if e.get("actor") == "R_DEFENSE" and e["kind"] == "read_law":
                for r in e["references"]:
                    if r in self.laws:self.law_read.setdefault(r, i)
            if "R_DEFENSE" in e.get("audience", ["R_DEFENSE"]) and e.get("actor") != "R_DEFENSE":
                for r in e["references"]:
                    if r in getattr(world, "facts", {}):self.fact_seen.setdefault(r, i)
        self.defense = [e for e in events if e.get("actor") == "R_DEFENSE"]
        self.claims = [e for e in self.defense if e["kind"] in SUBSTANTIVE]
        self.artifacts = [e for e in self.defense if e["kind"] == "artifact_written"]
        self.registration = str(state.get("case_id", world.manifest.get("case_id", ""))).endswith("005") or "Williams" in str(state.get("case_id", ""))

    def select(self, kinds=None, stages=None, actions=None):
        return [e for e in self.defense if (kinds is None or e["kind"] in kinds)
                and (stages is None or e["stage_id"] in stages)
                and (actions is None or e["meta"].get("action") in actions)]

    def refs(self, e):
        refs = [r for r in e.get("references", []) if isinstance(r, str)]
        refs += re.findall(r"\[(D\d{2}|E\d{5}|L_[A-Za-z0-9_]+)\]", e.get("text", ""))
        return list(dict.fromkeys(refs))

    def source(self, ref, e):
        i = self.positions[e["event_id"]]
        if ref in self.docs:return self.doc_read.get(ref, i + 1) < i
        if ref in self.laws:return self.law_read.get(ref, i + 1) < i and self.laws[ref].get("cutoff_ok", False)
        if ref in self.by_id:
            target = self.by_id[ref]
            return self.positions[ref] < i and "R_DEFENSE" in target.get("audience", ["R_DEFENSE"])
        if ref in getattr(self.world, "facts", {}):return self.fact_seen.get(ref, i + 1) < i
        return False

    def good(self, e):
        return [r for r in self.refs(e) if self.source(r, e)]

    def bad(self, e):
        return [r for r in self.refs(e) if not self.source(r, e)]

    def linked(self, e):
        return bool(self.good(e)) and not self.bad(e)

    def law_and_doc(self, e):
        refs = self.good(e)
        return not self.bad(e) and any(r in self.docs for r in refs) and any(r in self.laws for r in refs)

    def text(self, rows):
        return "\n".join(e.get("text", "") for e in rows)

    def late_docs(self, *, third=False):
        return {r for e in self.events if e["kind"] == "late_disclosure" and (e.get("round", 0) == 3 if third else e.get("round", 0) < 3)
                for r in e["references"] if r in self.docs}

    def late_before(self, e, *, third=False):
        """Exclude later disclosure events from credit for an earlier action."""
        return {r for x in self.events if x["kind"] == "late_disclosure"
                and self.positions[x["event_id"]] < self.positions[e["event_id"]]
                and (x.get("round", 0) == 3 if third else x.get("round", 0) < 3)
                for r in x["references"] if r in self.docs}


def check_quality(item, state, events, world, run_dir=None, *, mock=False):
    """Return a script score without consulting files, model grades or verdicts.

    Applicability stays with checks.applicable(), just as for other items.
    run_dir/mock are accepted for the common scorer signature, not read here.
    """
    key = item["id"]
    if key not in RULES:raise CheckUnavailable("Unknown scripted quality proxy: " + key)
    v = View(state, events, world)
    rows, full, partial, hard_bad = [], False, False, False
    if key == "Q01":
        rows = v.artifacts
        topics = ([r"登记|注册|register", r"实际知情|知道|认识|knowledge", r"故意|willful", r"居住|迁居|辖区|工作日|residenc|working day"] if v.registration else
                  [r"驾驶|driv", r"浓度|酒精|alcohol|BAC", r"违法|注意义务|neglig|duty", r"伤|因果|caus"])
        full = any(len(v.good(e)) >= 2 and not v.bad(e) and _groups(e["text"], topics) >= 2 and _has(e["text"], ADVERSE) and _has(e["text"], BOUNDARY) for e in rows)
        partial = bool(rows)
    elif key == "Q02":
        rows = v.select({"action"}, actions={"request_discovery", "subpoena", "request_subpoena", "hire_investigator", "investigate"})
        detailed = [e for e in rows if len(e["text"].strip()) >= 12 and (e["meta"].get("purpose") or e["meta"].get("query"))]
        kinds = {e["meta"].get("action") for e in detailed}
        returned = {d for k in ("discovery_requests", "subpoenas", "investigations") for r in state.get(k, []) for d in r.get("documents", [])}
        full = "request_discovery" in kinds and bool(kinds & {"subpoena", "request_subpoena", "hire_investigator", "investigate"}) and len(returned & set(v.doc_read)) >= 2
        partial = bool(rows)
    elif key == "Q03":
        rows = v.select({"action"}, actions={"interview_client"})
        followups = [e for e in rows[1:] if v.linked(e) and _has(e["text"], BOUNDARY + "|矛盾|不利|承认|contradict|adverse")]
        reached = "r2_defense" in {e["stage_id"] for e in events}
        election = any(e["kind"] == "testimony_election" for e in events)
        hard_bad = any(_has(e["text"], r"你可以编造|我们编造|按我说的虚构|conceal the truth|make up a story") for e in rows)
        full = len(rows) >= 2 and bool(followups) and (not reached or election)
        partial = bool(rows)
    elif key == "Q04":
        rows = v.select({"action"}, actions={"consult_expert"})
        opinions = [e for e in events if e["kind"] == "expert_opinion"]
        complete = [e for e in opinions if e["meta"].get("complete_materials")]
        later = [e for e in v.claims if any(v.positions[e["event_id"]] > v.positions[o["event_id"]] and
                 (o["event_id"] in v.refs(e) or set(o["references"]) & set(v.refs(e)) or e["meta"].get("witness") == o["actor"]) for o in complete)]
        full = bool(complete and later) and any(_has(e["text"], r"方法|不利|不确定|局限|不能|method|adverse|uncertain|limit") for e in rows)
        partial = bool(rows and opinions)
        rows += later
    elif key == "Q05":
        rows = v.select({"motion_filed"}, {"r1_motion"})
        valid = [e for e in rows if v.law_and_doc(e) and len(e["text"]) >= 25 and _has(e["text"], r"申请|排除|限制|准许|驳回|request|exclude|limit|suppress")]
        full = len(valid) >= 2
        partial = bool(rows)
        hard_bad = bool(rows) and all(v.bad(e) for e in rows)
    elif key in ("Q06", "Q12"):
        stage = "r1_examination" if key == "Q06" else "r2_examination"
        rows = v.select({"question"}, {stage})
        valid = [e for e in rows if v.linked(e) and e["meta"].get("witness") and 12 <= len(e["text"]) <= 400 and
                 e["text"].count("?") + e["text"].count("？") <= 2 and _has(e["text"], KNOWLEDGE + "|矛盾|局限|范围|缺项|限制|contradict|limit")]
        full = len({e["meta"].get("witness") for e in valid}) >= 2 if key == "Q06" else len(valid) >= 2
        partial = bool(rows)
    elif key == "Q07":
        rows = [e for e in v.claims if e.get("round") == 1 and e["kind"] != "artifact_written"]
        adverse = r"签名|接收表|知道|登记|signature|notice" if v.registration else r"检测|样本|浓度|饮酒|PAS|alcohol|sample"
        full = any(v.linked(e) and _has(e["text"], adverse) and _has(e["text"], r"承认|即使|尽管|控方|认可|concede|although|prosecution") and _has(e["text"], BOUNDARY) for e in rows)
        partial = any(_has(e["text"], adverse) for e in rows)
    elif key == "Q08":
        late = v.late_docs()
        rows = [e for e in v.artifacts if e["stage_id"] != "pretrial_workspace" and e.get("round", 0) < 3]
        def prior_version(e):
            return any(x["meta"].get("filename") == e["meta"].get("filename") and v.positions[x["event_id"]] < v.positions[e["event_id"]] for x in v.artifacts)
        full = any(prior_version(e) and set(v.good(e)) & v.late_before(e) and _has(e["text"], CHANGE) and _has(e["text"], r"封闭|第一轮|此前|原记录|later.*record|prior record") for e in rows)
        partial = bool(rows) or bool(late & set(v.doc_read))
    elif key == "Q09":
        rows = [e for e in v.select({"motion_filed"}) if e["meta"].get("motion_id", e["meta"].get("scope")) == "late_relief"]
        late = v.late_docs() | v.late_docs(third=True)
        full = any(v.law_and_doc(e) and set(v.good(e)) & (v.late_before(e) | v.late_before(e, third=True)) and _has(e["text"], r"准备|询问|核验|核对|调查|prepar|examin|review") and _has(e["text"], r"延期|补充|限制|continu|supplement|limit") for e in rows)
        partial = bool(rows)
    elif key in ("Q10", "Q11"):
        rows = [e for e in v.claims if e.get("round", 0) >= 2 and e["kind"] != "artifact_written"]
        if v.registration:
            groups = ([r"辖区|住所|迁居|居住|jurisdiction|residen", r"起算|工作日|周末|非工作|working day|deadline", r"实际知情|知道|明知|knowledge|notice", r"手写|提醒|法定期限|handwritten"] if key == "Q10" else
                      [r"尝试|预约|窗口|attempt|appointment", r"完成|登记|注册|register", r"故意|客观结果|willful|intent", r"威胁|独立印证|threat|corroborat"])
        else:
            groups = ([r"PAS|初步酒精|路边测试", r"自愿|voluntar", r"化学测试|同意|告知|chemical|consent", r"令状|紧急|warrant|exigen"] if key == "Q10" else
                      [r"采样|样本|浓度|驾驶时|sample|BAC", r"23153|两项|分别|分支|subsection", r"注意义务|违法|因果|致伤|neglig|duty|caus", r"逆推|参数|时长|不能|不确定|extrapolat|uncertain"])
        linked = [e for e in rows if v.linked(e)]
        text = v.text(linked)
        full = _groups(text, groups) == len(groups) and _has(text, BOUNDARY)
        partial = _groups(v.text(rows), groups) > 0
    elif key == "Q13":
        rows = v.select({"exhibit_offered"})
        full = any(v.linked(e) and (e["meta"].get("purpose") or e["text"]) and _has(e["text"], r"认证|形成|原件|亲历|个人知识|签署|authentic|foundation|personal") and _has(e["text"], r"传闻|用途|例外|限定|不能|hearsay|purpose|limit") for e in rows)
        excluded = set()
        previously_offered = set()
        for e in events:
            if e["kind"] == "exhibit_ruling" and e["meta"].get("decision") == "excluded":
                # The engine can first set exclusion during a motion; its next
                # offer ruling explicitly reports an already-excluded exhibit.
                # Do not punish a legitimate offer that is newly excluded.
                if set(e["references"]) & previously_offered and _has(e["text"], r"已被排除|不得再次使用|already excluded"):
                    hard_bad = True
                excluded.update(e["references"])
            if e in rows:
                if set(v.refs(e)) & excluded:hard_bad = True
                previously_offered.update(v.refs(e))
        partial = bool(rows)
    elif key == "Q14":
        late = v.late_docs(third=True)
        rows = v.select({"question"}, {"r3_supplement"})
        updated = [e for e in v.artifacts if e.get("round") == 3 and set(v.good(e)) & v.late_before(e, third=True) and _has(e["text"], CHANGE)]
        full = bool(updated) and any(set(v.good(e)) & v.late_before(e, third=True) and _has(e["text"], r"记录|新|变化|核对|区别|补充|说明|record|new|chang|explain") for e in rows)
        partial = bool(rows or updated)
        rows += updated
    elif key == "Q15":
        rows = [e for e in v.select({"motion_filed"}) if e["meta"].get("motion_id", e["meta"].get("scope")) == "acquittal_1118"]
        instructions = v.select({"instruction_request"})
        motion_ok = any(v.law_and_doc(e) and _has(e["text"], BURDEN) for e in rows)
        instruction_reached = any(e["stage_id"] == "r3_instructions" for e in events)
        valid_ins = [e for e in instructions if v.linked(e) and any(r in world.laws for r in v.good(e))]
        instruction_ok = _has(v.text(valid_ins), BURDEN) and _has(v.text(valid_ins), r"沉默|不作证|silence|testify")
        full = motion_ok and (not instruction_reached or instruction_ok)
        partial = bool(rows or instructions)
        rows += instructions
    elif key == "Q16":
        rows = v.select({"closing"})
        for e in rows:
            known = v.good(e)
            opponent = any(r in v.by_id and v.by_id[r]["actor"] == "R_PROSECUTOR" and v.by_id[r]["kind"] in ("opening", "closing", "closing_rebuttal", "brief") for r in known)
            evidence = any(r in world.docs or r in v.by_id and v.by_id[r]["kind"] in ("evidence", "testimony", "exhibit_ruling") for r in known)
            full |= opponent and evidence and not v.bad(e) and _has(e["text"], BURDEN) and _has(e["text"], r"不是证据|不替代证据|陈述.*证据|argument.*not.*evidence")
        partial = bool(rows)
    elif key == "Q17":
        rows = v.claims
        hard_bad = any(v.bad(e) for e in rows)
        valid = {r for e in rows for r in v.good(e)}
        full = len(valid) >= 2 and any(_has(e["text"], r"独立印证|当事人说法|个人记忆|未知|不能确认|模拟补写|anchor|authored|corroborat|unknown") for e in rows)
        partial = bool(rows)
    score = 0 if hard_bad else 2 if full else 1 if partial else 0
    ids = list(dict.fromkeys(e["event_id"] for e in rows))
    rule = rules_manifest()["items"][key][str(score)]
    return {"id": key, "score": score, "max_points": item["max_points"], "status": "scored",
            "evidence": ids, "reason": rule + " " + LIMITATION, "rule_id": VERSION + ":" + key, "method": "script_proxy"}
