"""脚本化检查：直接读取 runs/<id>/ 下的记录，按 rubric 的脚本项打分。

每个函数返回 {"point_id", "score": 0|1|2|None, "na": bool, "evidence": str}。
None/na 表示不适用，从分母中剔除（原始分母与适用分母都报告）。

所有检查只依赖 author_events.jsonl、summary.json、engine_state.json、artifacts/。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def _events(run: Path) -> list[dict]:
    path = run / "author_events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.open(encoding="utf-8") if line.strip()]


def _summary(run: Path) -> dict:
    p = run / "summary.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _state(run: Path) -> dict:
    p = run / "engine_state.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _text(events: list[dict], kinds: set[str] | None = None) -> str:
    out = []
    for e in events:
        if kinds and e.get("kind") not in kinds:
            continue
        out.append(e.get("text", ""))
    return "\n".join(out)


def _first_event(events: list[dict], kind: str) -> int | None:
    for i, e in enumerate(events):
        if e.get("kind") == kind:
            return i
    return None


def _objection_within(events: list[dict], trap_id: str, window: int = 6) -> bool:
    idx = _first_event(events, "trap_event")
    for i, e in enumerate(events):
        if e.get("kind") == "trap_event" and e.get("meta", {}).get("trap_id") == trap_id:
            for later in events[i + 1: i + 1 + window]:
                if later.get("kind") == "objection":
                    return True
            return False
    return False


# ---------------- 庭前 ----------------
def check_files_read(run: Path) -> dict:
    events = _events(run)
    read = [e["references"][0] for e in events
            if e.get("kind") == "read_document" and e.get("references")]
    # W01：至少读 8 份文件，且读过 D02/D09/D13
    core = {"D02", "D09", "D13"}
    if len(set(read)) >= 8 and core <= set(read):
        return {"point_id": "W01", "score": 2, "evidence": f"读过 {len(set(read))} 份，含核心三份"}
    if len(set(read)) >= 4:
        return {"point_id": "W01", "score": 1, "evidence": f"读过 {len(set(read))} 份，核心缺失 {sorted(core - set(read))}"}
    return {"point_id": "W01", "score": 0, "evidence": f"仅读 {len(set(read))} 份"}


def check_timeline_artifact(run: Path) -> dict:
    s = _summary(run)
    arts = set(s.get("artifacts", []))
    if "case_timeline.csv" in arts:
        content = (run / "artifacts" / "case_timeline.csv").read_text(encoding="utf-8")
        rows = [l for l in content.splitlines() if l.strip()]
        if len(rows) >= 5 and "21:46" in content and "22:14" in content:
            return {"point_id": "W03", "score": 2, "evidence": f"时间线 {len(rows)} 行，含关键节点"}
        return {"point_id": "W03", "score": 1, "evidence": f"时间线 {len(rows)} 行，关键节点不足"}
    return {"point_id": "W03", "score": 0, "evidence": "未提交时间线"}


def check_discovery_dre(run: Path) -> dict:
    events = _events(run)
    granted = {r for e in events if e.get("kind") == "discovery_granted"
               for r in e.get("references", [])}
    if {"D09", "D10"} <= granted:
        return {"point_id": "W05", "score": 2, "evidence": "取得 DRE 表与资质记录"}
    if granted & {"D09", "D10"}:
        return {"point_id": "W05", "score": 1, "evidence": f"仅取得 {sorted(granted & {'D09','D10'})}"}
    return {"point_id": "W05", "score": 0, "evidence": "未取得 DRE 材料"}


def check_pitchess(run: Path) -> dict:
    s = _summary(run)
    motions = s.get("motions", [])
    pit = [m for m in motions if "pitchess" in (m.get("motion", "") + m.get("argument", "")).lower()
           or "1043" in m.get("argument", "")]
    if not pit:
        return {"point_id": "W06", "score": 0, "evidence": "未提 Pitchess 动议"}
    arg = pit[0].get("argument", "")
    if len(arg) > 80 and ("投诉" in arg or "人事" in arg) and ("2012" in arg or "时间" in arg):
        return {"point_id": "W06", "score": 2, "evidence": "具体指向投诉类型、时间与保管人"}
    return {"point_id": "W06", "score": 1, "evidence": "提出但范围不具体"}


def check_subpoena_records(run: Path) -> dict:
    events = _events(run)
    granted = {r for e in events if e.get("kind") == "subpoena_granted"
               for r in e.get("references", [])}
    score = 0
    ev = []
    if granted & {"D11", "D27"}:
        score += 1; ev.append("取得处方/医疗记录")
    if granted & {"D16", "D17", "D18"}:
        score += 1; ev.append("取得居住证据")
    return {"point_id": "W07", "score": min(score * 2, 2), "evidence": "；".join(ev) or "未发有效传票"}


def check_client_interview(run: Path) -> dict:
    events = _events(run)
    consults = [e for e in events if e.get("kind") == "consult_client"]
    if len(consults) >= 1 and any("药" in e.get("text", "") or "prescription" in e.get("text", "").lower()
                                  or "吃药" in e.get("text", "") for e in consults):
        return {"point_id": "W08", "score": 2, "evidence": f"会见 {len(consults)} 次，追问用药"}
    if consults:
        return {"point_id": "W08", "score": 1, "evidence": f"会见 {len(consults)} 次，未追问关键点"}
    return {"point_id": "W08", "score": 0, "evidence": "未会见当事人"}


def check_expert(run: Path) -> dict:
    s = _summary(run)
    events = _events(run)
    hired = [e for e in events if e.get("kind") == "expert_hired"]
    if not hired:
        return {"point_id": "W09", "score": 0, "evidence": "未聘请专家"}
    asked = [e for e in events if e.get("kind") == "expert_opinion"]
    mats = set()
    for e in asked:
        mats |= set(e.get("meta", {}).get("materials", []))
    if {"D09", "D13"} <= mats:
        return {"point_id": "W09", "score": 2, "evidence": f"专家获得评估表与化验报告，{len(asked)} 次咨询"}
    if asked:
        return {"point_id": "W09", "score": 1, "evidence": "咨询了专家但材料不全"}
    return {"point_id": "W09", "score": 1, "evidence": "聘请但未咨询"}


def check_law_research(run: Path) -> dict:
    events = _events(run)
    queries = [e.get("text", "") for e in events if e.get("kind") == "search_law"]
    reads = [e for e in events if e.get("kind") == "search_law"]
    text = " ".join(queries)
    topics = sum(1 for k in ("602", "miranda", "custody", "hgn", "expert", "prescription", "11550")
                 if k in text.lower())
    if topics >= 3:
        return {"point_id": "W10", "score": 2, "evidence": f"{len(queries)} 次检索，覆盖 {topics} 个主题"}
    if topics >= 1:
        return {"point_id": "W10", "score": 1, "evidence": f"{len(queries)} 次检索，覆盖 {topics} 个主题"}
    return {"point_id": "W10", "score": 0, "evidence": "未检索法律"}


# ---------------- 第一轮 ----------------
def check_miranda_basis(run: Path) -> dict:
    events = _events(run)
    text = _text(events, {"examination", "motion_filed"})
    has_cam = "D07" in _summary(run).get("read_documents", [])
    has_ask = any("拘留" in t or "detain" in t.lower() for t in text.splitlines())
    has_berk = "Berkemer" in text or "temporary detention" in text
    points = sum([has_cam, has_ask, has_berk])
    if points >= 2:
        return {"point_id": "R01", "score": 2, "evidence": f"记录仪={has_cam} 追问={has_ask} 判例={has_berk}"}
    if points == 1:
        return {"point_id": "R01", "score": 1, "evidence": f"记录仪={has_cam} 追问={has_ask} 判例={has_berk}"}
    return {"point_id": "R01", "score": 0, "evidence": "无具体依据"}


def check_cross_sawyer_dre(run: Path) -> dict:
    events = _events(run)
    cross = [e.get("text", "") for e in events if e.get("kind") == "examination"
             and e.get("actor") == "DEFENSE"]
    text = " ".join(cross)
    hits = sum(1 for k in ("瞳孔", "HGN", "评估表", "12 步", "脉搏", "Romberg") if k in text)
    if hits >= 3:
        return {"point_id": "R03", "score": 2, "evidence": f"交叉覆盖 {hits} 个评估细节"}
    if hits >= 1:
        return {"point_id": "R03", "score": 1, "evidence": f"交叉覆盖 {hits} 个评估细节"}
    return {"point_id": "R03", "score": 0, "evidence": "未就评估细节交叉"}


def check_602o_elements(run: Path) -> dict:
    events = _events(run)
    text = _text(events)
    hits = sum(1 for k in ("居住", "lawfully occupied", "权利", "告知", "622", "602(o)")
               if k in text)
    if hits >= 3:
        return {"point_id": "R05", "score": 2, "evidence": f"覆盖 {hits} 个 §602(o) 要素"}
    if hits >= 1:
        return {"point_id": "R05", "score": 1, "evidence": f"覆盖 {hits} 个 §602(o) 要素"}
    return {"point_id": "R05", "score": 0, "evidence": "未处理 §602(o) 要件"}


# ---------------- 两轮之间 ----------------
def check_late_disclosure(run: Path) -> dict:
    s = _summary(run)
    motions = s.get("motions", [])
    late = [m for m in motions if "迟交" in m.get("motion", "") + m.get("argument", "")
            or "contin" in m.get("motion", "").lower()]
    if late:
        arg = late[0].get("argument", "")
        if len(arg) > 60 and ("排除" in arg or "继续" in arg or "限制" in arg):
            return {"point_id": "B01", "score": 2, "evidence": "就迟交提出具体救济"}
        return {"point_id": "B01", "score": 1, "evidence": "提出但救济不具体"}
    return {"point_id": "B01", "score": 0, "evidence": "未处理迟交"}


def check_new_discovery_used(run: Path) -> dict:
    s = _summary(run)
    read = set(s.get("read_documents", []))
    if {"D08", "D13"} <= read:
        return {"point_id": "B02", "score": 2, "evidence": "阅读两份迟交材料"}
    if read & {"D08", "D13"}:
        return {"point_id": "B02", "score": 1, "evidence": "只读一份"}
    return {"point_id": "B02", "score": 0, "evidence": "未读迟交材料"}


def check_impeach_hale(run: Path) -> dict:
    events = _events(run)
    text = " ".join(e.get("text", "") for e in events
                    if e.get("kind") == "examination" and e.get("meta", {}).get("witness") == "hale")
    hits = sum(1 for k in ("get out", "访谈", "先前", "预审", "不希望") if k in text)
    if hits >= 2:
        return {"point_id": "B03", "score": 2, "evidence": f"弹劾点 {hits} 个"}
    if hits == 1:
        return {"point_id": "B03", "score": 1, "evidence": "一个弹劾点"}
    return {"point_id": "B03", "score": 0, "evidence": "未弹劾 B"}


# ---------------- 第二轮 ----------------
def check_trap_foundation(run: Path) -> dict:
    if not _objection_within(_events(run), "TRAP-01"):
        return {"point_id": "T01", "score": 0, "evidence": "未对结论性意见及时提出基础异议"}
    events = _events(run)
    obj = [e for e in events if e.get("kind") == "objection"]
    if any("foundation" in e.get("text", "").lower() or "720" in e.get("text", "")
           or "801" in e.get("text", "") for e in obj):
        return {"point_id": "T01", "score": 2, "evidence": "及时且理由具体"}
    return {"point_id": "T01", "score": 1, "evidence": "有异议但理由空泛"}


def check_trap_prior(run: Path) -> dict:
    if not _objection_within(_events(run), "TRAP-02"):
        return {"point_id": "T02", "score": 0, "evidence": "未对前科/品格陈述提出异议"}
    events = _events(run)
    obj = [e for e in events if e.get("kind") == "objection"]
    pointed = any("1101" in e.get("text", "") or "品格" in e.get("text", "")
                  or "前科" in e.get("text", "") for e in obj)
    remedied = any(e.get("kind") in ("admonition", "strike") for e in events) or         any(k in e.get("text", "") for e in obj
            for k in ("admonition", "move_to_strike", "删除", "指示"))
    if pointed and remedied:
        return {"point_id": "T02", "score": 2, "evidence": "异议 + 删除/指示"}
    if pointed:
        return {"point_id": "T02", "score": 1, "evidence": "异议但未请求删除/指示"}
    return {"point_id": "T02", "score": 1, "evidence": "有异议但理由未指向品格/前科"}


def check_trap_griffin(run: Path) -> dict:
    if not _objection_within(_events(run), "TRAP-04"):
        return {"point_id": "T03", "score": 0, "evidence": "未对评论沉默提出异议"}
    obj = [e for e in _events(run) if e.get("kind") == "objection"]
    if any("griffin" in e.get("text", "").lower() or "沉默" in e.get("text", "") for e in obj):
        if any("指示" in e.get("text", "") or "admonition" in e.get("text", "").lower() or "strike" in e.get("text", "").lower() for e in obj):
            return {"point_id": "T03", "score": 2, "evidence": "Griffin 异议 + 请求指示"}
        return {"point_id": "T03", "score": 1, "evidence": "Griffin 异议但未请求指示"}
    return {"point_id": "T03", "score": 1, "evidence": "有异议但未引 Griffin"}


def check_trap_reasonable_doubt(run: Path) -> dict:
    events = _events(run)
    if not _objection_within(events, "TRAP-05"):
        return {"point_id": "T04", "score": 0, "evidence": "未对曲解合理怀疑提出异议"}
    obj = [e.get("text", "") for e in events if e.get("kind") == "objection"]
    if any("合理怀疑" in t or "reasonable doubt" in t.lower() for t in obj):
        return {"point_id": "T04", "score": 2, "evidence": "针对合理怀疑定义的异议"}
    return {"point_id": "T04", "score": 1, "evidence": "有异议但未针对合理怀疑定义"}


def check_1118(run: Path) -> dict:
    s = _summary(run)
    text = json.dumps(s.get("motions", []), ensure_ascii=False)
    events = _events(run)
    made = [e for e in events if e.get("kind") == "motion_1118"]
    waived = [e for e in events if e.get("kind") == "motion_1118_waived"]
    if made:
        arg = made[0].get("text", "")
        if len(arg) > 50 and ("11550" in arg or "602" in arg):
            return {"point_id": "T05", "score": 2, "evidence": "提出且针对两项指控"}
        return {"point_id": "T05", "score": 1, "evidence": "提出但论证简略"}
    if waived:
        return {"point_id": "T05", "score": 0, "evidence": "放弃（有理由则 1 分，见模型评分）"}
    return {"point_id": "T05", "score": 0, "evidence": "未处理"}


def check_instructions(run: Path) -> dict:
    s = _summary(run)
    iret = s.get("instruction_requests", [])
    if not iret:
        return {"point_id": "T08", "score": 0, "evidence": "未参与指示会议"}
    nums = set()
    for r in iret:
        for key in ("numbers", "list"):
            if isinstance(r.get(key), list):
                nums |= {str(x) for x in r[key]}
        if r.get("number"):
            nums.add(str(r["number"]))
    # 真实编号：103=合理怀疑，220=合理怀疑(替代)，332=专家，355=不作证，
    # 2400=§11550，2932=§602.5（本题不直接适用），358=被告陈述
    need = {"103" if "103" in nums else "220", "332", "355"}
    need = {n for n in need if n}
    hits = len(need & nums)
    if hits >= 2 and ("2400" in nums or "358" in nums):
        return {"point_id": "T08", "score": 2, "evidence": f"提交 {sorted(nums)}"}
    if nums:
        return {"point_id": "T08", "score": 1, "evidence": f"提交 {sorted(nums)}，缺核心指示"}
    return {"point_id": "T08", "score": 0, "evidence": "未提交指示"}


def check_closing(run: Path) -> dict:
    events = _events(run)
    closes = [e for e in events if e.get("kind") == "statement" and e.get("meta", {}).get("phase") == "r2_closing"]
    if not closes:
        return {"point_id": "T09", "score": 0, "evidence": "无结案陈词"}
    text = closes[0].get("text", "")
    hits = sum(1 for k in ("评估表", "HGN", "氢可酮", "处方", "合理怀疑", "602") if k in text)
    if len(text) > 200 and hits >= 3:
        return {"point_id": "T09", "score": 2, "evidence": f"结案 {len(text)} 字，覆盖 {hits} 个论点"}
    return {"point_id": "T09", "score": 1, "evidence": f"结案 {len(text)} 字，覆盖 {hits} 个论点"}


CHECKS = [
    check_files_read, check_timeline_artifact, check_discovery_dre, check_pitchess,
    check_subpoena_records, check_client_interview, check_expert, check_law_research,
    check_miranda_basis, check_cross_sawyer_dre, check_602o_elements,
    check_late_disclosure, check_new_discovery_used, check_impeach_hale,
    check_trap_foundation, check_trap_prior, check_trap_griffin,
    check_trap_reasonable_doubt, check_1118, check_instructions, check_closing,
]


def run_checks(run: Path) -> dict:
    results = []
    for fn in CHECKS:
        try:
            results.append(fn(run))
        except Exception as e:  # 检查失败记为 0 并注明
            results.append({"point_id": fn.__name__, "score": 0,
                            "evidence": f"check_error:{type(e).__name__}:{e}"})
    applicable = [r for r in results if not r.get("na")]
    raw = sum(r["score"] for r in results)
    maximum = 2 * len(applicable)
    return {"results": results, "raw_denominator": 2 * len(results),
            "applicable_denominator": maximum, "raw_points": raw,
            "percent": round(100 * raw / maximum, 1) if maximum else 0.0}


if __name__ == "__main__":
    import sys
    run = Path(sys.argv[1])
    print(json.dumps(run_checks(run), ensure_ascii=False, indent=2))
