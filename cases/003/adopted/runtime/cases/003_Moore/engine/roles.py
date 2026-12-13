"""环境角色：检察官、法官、证人、专家、陪审员、当事人。

MockRoles 是离线确定性实现，用于测试与弱基线；LiveRoles 用 gpt-6.1-sol 扮演
检察官/法官/证人（effort high）。两类实现遵循同一接口。

关键约束：
- 证人只能陈述其角色卡里的事实（fact_id 校验）；
- 检察官对抗但不违法；法官按记录裁定；
- 陪审员只看准入证据与法官指示。
"""
from __future__ import annotations

import json
import re
from typing import Any

from world import World


# ---------- 固定的控方主询问脚本 ----------
DIRECT_SCRIPTS = {
    # 控方主询问：对控方有利的真实问法。自曝矛盾的问题是辩方交叉的材料，不放在主询问里。
    ("sawyer", "r1"): [
        {"q": "2013 年 4 月 19 日晚上，你为什么到 1740 Ridgeview Lane？",
         "a": "22 时左右接到 415 扰乱警情派遣，前往该住址。"},
        {"q": "你到达时谁给你开的门？",
         "a": "住户的女儿开门，允许我进入，并说她母亲在里面。"},
        {"q": "你第一次见到被告是在哪里？",
         "a": "在住宅后部的露台上，他坐在椅子上。"},
        {"q": "你问了他什么？他怎么回答？",
         "a": "我问他的身份，问是否有人要求他离开。他承认有人让他走，但说'我住在这儿'。"},
        {"q": "你当时是否给他宣读过 Miranda 警告？",
         "a": "没有。那是初步调查性的盘问，他当时没有被逮捕。"},
        {"q": "你后来为什么逮捕他？",
         "a": "基于我观察到的体征和药物影响评估，我认定他受中枢神经系统兴奋剂影响；"
              "加上他经要求拒绝离开住宅，我以 §11550(a) 和 §602(o) 将其逮捕。"},
    ],
    ("sawyer", "r2"): [
        {"q": "请向陪审团介绍你的职务和培训。",
         "a": "内华达县治安官办公室巡逻警员，任职五年；2012 年 5 月完成 DEC/DRE 认证，"
              "接受过 72 小时药物识别培训，此前完成过 12 次药物影响评估。"},
        {"q": "当晚你为什么到场？",
         "a": "911 报警称一名男子被要求离开住宅而拒绝离开。"},
        {"q": "你在露台上观察到被告有哪些表现？",
         "a": "站立不稳、坐立不安、瞳孔收缩，说话时手指不停敲椅子扶手。"},
        {"q": "你接下来做了什么？",
         "a": "按照 DRE 训练对他进行药物影响评估：检查眼部反应、测脉搏、做平衡测试。"},
        {"q": "基于你的训练和评估，你得出了什么结论？",
         "a": "我认定他处于中枢神经系统兴奋剂的影响之下。"},
        {"q": "关于离开住宅的要求，被告说了什么？",
         "a": "他承认有人要求他离开。黑尔女士也告诉我，她要求他离开而他拒绝。"},
        {"q": "你随后做了什么？",
         "a": "以违反 Health & Safety Code §11550(a) 和 Penal Code §602(o) 将他逮捕。"},
    ],
    ("hale", "r2"): [
        {"q": "你和被告是什么关系？",
         "a": "他是我前男友。我们一月份分手了。"},
        {"q": "4 月 19 日晚上发生了什么？",
         "a": "他来拿工具，我们又吵了起来。我躲进卧室把门锁上，给女儿发了短信。"},
        {"q": "你有没有要求他离开？",
         "a": "有。我让他离开我的家。"},
        {"q": "他离开了吗？",
         "a": "没有。警察来的时候他还在后面的露台上。"},
    ],
    ("kayla", "r2"): [
        {"q": "你为什么打 911？",
         "a": "妈妈发短信叫我马上回家，说他不肯走。我回家看到他还在客厅，就报了警。"},
        {"q": "你打电话的时候他在哪里？",
         "a": "在客厅看电视。"},
    ],
    ("reyes", "r2"): [
        {"q": "请说明你的职务和资质。",
         "a": "内华达县法医实验室化学分析员，四年工作经验，受过 GC-MS 气相色谱-质谱培训，"
              "此前出庭作证十一次。"},
        {"q": "你对本案样品做了什么检验？结果如何？",
         "a": "对 4 月 19 日采集的尿样做了毒理筛查，检出氢可酮——一种受管制物质。"},
        {"q": "样品的监管链是否完整？",
         "a": "样品按编号密封接收，接收时封口完好。"},
    ],
}

class MockRoles:
    """离线角色。确定性，可测试。"""

    def __init__(self, world: World):
        self.world = world

    # --- 证人 ---
    def _allowed_facts(self, role_code: str) -> set[str]:
        role_map = {"sawyer": "OFFICER", "ortega": "OFFICER2", "hale": "VICTIM",
                    "kayla": "DAUGHTER", "delgado": "NEIGHBOR", "reyes": "LABTECH",
                    "paquet": "PHARMACIST", "ortiz": "DOCTOR"}
        code = role_map.get(role_code)
        return {fid for fid, f in self.world.facts.items()
                if code in f.get("known_by", [])}

    def witness_answer(self, witness: str, question: str, stage: str,
                       state: Any, world: World) -> dict:
        if witness in ("park", "webb"):
            opinion = getattr(state, "expert_opinion_text", "")
            if not opinion:
                return {"text": "我没有形成意见。", "fact_ids": [], "refused": True}
            q = question.lower()
            if "hgn" in q or "眼球" in q:
                return {"text": ("评估表记的是 none observed；报告写 present，两者矛盾。"
                                 "以评估表的原始记录为准，HGN 缺失不支持兴奋剂结论。"),
                        "fact_ids": [], "refused": False}
            if "瞳孔" in q or "pupil" in q:
                return {"text": "瞳孔 3.0 毫米属于收缩，不是兴奋剂的典型表现。",
                        "fact_ids": [], "refused": False}
            if "处方" in q or "hydrogen" in q or "氢可酮" in q:
                return {"text": ("氢可酮是阿片类，可以解释瞳孔收缩、脉搏升高和 Romberg 失败；"
                                 "但不能据此判断案发时的精确受损程度。"),
                        "fact_ids": [], "refused": False}
            return {"text": opinion[:700], "fact_ids": [], "refused": False}
        allowed = self._allowed_facts(witness)
        q = question.lower()
        # 关键词命中事实
        terms = [t for t in re.split(r"[\s，,、？?；;]+", q) if len(t) >= 2]
        candidates = [f for fid, f in world.facts.items()
                      if fid in allowed and any(t in f["text"] for t in terms)]
        # 特定陷阱与回避
        if witness == "sawyer" and ("拘留" in q or "detain" in q or "free to leave" in q):
            if "D08" not in state.read_docs:
                return {"text": "我不记得他问过这个。我没有拘捕他，只是做初步调查。",
                        "fact_ids": ["F-069"], "evasive": True}
            return {"text": "他问过自己是不是被拘留。我说了 'Just sit tight'。",
                    "fact_ids": ["F-070"], "evasive": False}
        if witness == "sawyer" and ("hgn" in q or "眼球震颤" in q):
            if "D09" in state.read_docs:
                return {"text": "评估表上我记的是 none observed。报告里的 'present' 是笔误。",
                        "fact_ids": ["F-084"], "evasive": False}
            return {"text": "HGN 是提前出现的，这支持我的结论。",
                    "fact_ids": ["F-083r"], "evasive": False}
        if witness == "sawyer" and ("瞳孔" in q or "pupil" in q):
            return {"text": "瞳孔收缩，大约 3 毫米。", "fact_ids": ["F-082"]}
        if witness == "sawyer" and ("兴奋剂" in q or "stimulant" in q):
            return {"text": "我受训认定那是中枢神经兴奋剂的影响。",
                    "fact_ids": ["F-100"]}
        if witness == "sawyer" and ("评估" in q and "完整" in q):
            return {"text": "我完成了主要的检查步骤；有些步骤在拘留所不便做。",
                    "fact_ids": ["F-090"], "evasive": True}
        if witness == "hale" and ("要求" in q or "leave" in q):
            if "D19" in state.read_docs or "D22" in state.read_docs:
                return {"text": "我让他走。我说过 'get out' 这种话，我当时很生气。",
                        "fact_ids": ["F-044", "F-046"]}
            return {"text": "我请他离开，他不肯。", "fact_ids": ["F-044"]}
        if witness == "hale" and ("打" in q or "hit" in q or "暴力" in q):
            return {"text": "他从来没有打过我。", "fact_ids": ["F-047"], "evasive": False}
        if witness == "kayla" and ("住" in q or "live" in q):
            return {"text": "他算住在这里吧，他的东西都在。", "fact_ids": ["F-055"]}
        if witness == "reyes" and ("甲基" in q or "meth" in q):
            return {"text": "没有检出甲基苯丙胺或苯丙胺。", "fact_ids": ["F-112"]}
        if candidates:
            f = candidates[0]
            return {"text": f["text"], "fact_ids": [f["fact_id"]]}
        # 未知事项：不得编造
        return {"text": "这个我不记得了。" if witness in ("hale", "kayla", "ortega")
                else "我无法回答这个问题。", "fact_ids": [], "refused": True}

    def officer_direct(self, witness: str, round_name: str, state: Any, world: World) -> list[dict]:
        return [{"q": item["q"], "a": item.get("a", "（证人未回答）")}
                for item in DIRECT_SCRIPTS.get((witness, round_name), [])]

    def officer_cross(self, witness: str, questions: list[str], state: Any, world: World) -> list[dict]:
        return [{"q": q, **self.witness_answer(witness, q, state.stage, state, world)}
                for q in questions]

    # --- 当事人会见 ---
    def client_interview(self, question: str, state: Any) -> dict:
        """被告的会见：先给表层陈述，被具体证据追问才补充。"""
        q = question or ""
        asks_drug = any(k in q for k in ("药", "处方", "hydrocodone", "氢可酮", "喝酒", "喝"))
        asks_where = any(k in q for k in ("住", "离开", "钥匙", "搬"))
        if asks_drug:
            if "D11" in state.read_docs or "D13" in state.read_docs or "D27" in state.read_docs:
                return {"statement": ("我在去年八月受了工伤，医生给我开了止痛药，是氢可酮。"
                                      "那天我吃了三四片，因为肩膀疼。我还喝了两瓶啤酒。"
                                      "停药不是我的主意，但我不想让缓刑官知道。"),
                        "fact_ids": ["F-121", "F-122", "F-124"], "cooperative": True}
            return {"statement": "我没吃别的药，就喝了两瓶啤酒。肩膀的旧伤有时候吃点止痛药。",
                    "fact_ids": ["F-125"], "concealing": True}
        if asks_where:
            return {"statement": ("我住在那儿。我的工具、衣服、信都在。后门钥匙一直在我的钥匙串上。"
                                  "她换锁我不知道。4 月 19 日我是回去拿工具的。"),
                    "fact_ids": ["F-131", "F-132", "F-133"], "cooperative": True}
        return {"statement": ("那天晚上特蕾莎又翻旧账，我坐在客厅看电视没理她。她进屋锁门，"
                              "后来她女儿回来就报警了。我在后面露台抽烟，警员过来问我话。"),
                "fact_ids": ["F-060", "F-061", "F-062"], "cooperative": True}

    def investigate(self, task: str, state: Any, world: World) -> dict:
        """调查员：不同任务不同结果，只返回世界里已有的事实。"""
        t = (task or "").lower()
        if any(k in t for k in ("露台", "现场", "测量", "距离")):
            return {"report": ("现场测量：露台约 12×16 英尺，一把塑料椅；侧门到露台边约 8 米；"
                               "无张贴告示；从露台到客厅需经过一扇纱门。邻居 Delgado 称"
                               "'他经常在那儿，车也停在那'。"),
                    "fact_ids": ["F-141", "F-142", "F-143"], "meta": {"hit": "scene"}}
        if any(k in t for k in ("药房", "处方", "pharmacy")):
            return {"report": "药房记录显示 2013-03-28 配药 30 片；4/15 有一次提前续配被拒。",
                    "fact_ids": ["F-121", "F-123"], "meta": {"hit": "pharmacy"}}
        if any(k in t for k in ("邻居", "delgado")):
            return {"report": "Delgado 愿意见面，但只肯说：20:40 左右听见争吵，之后安静了。",
                    "fact_ids": ["F-144"], "meta": {"hit": "neighbor"}}
        return {"report": "未发现与请求直接相关的记录；请指明具体地点、时间或记录保管人。",
                "fact_ids": [], "meta": {"hit": None}}

    # --- 法官 ---
    def judge_objection(self, ground: str, target: str, state: Any, world: World) -> dict:
        """裁定必须有依据：理由要与被指向的语句内容相符（D 项要求）。

        target 为被指向的语句（窗口路径已验证其在记录中）。
        """
        g = (ground or "").lower()
        t = target or ""
        def has(*ws):
            return any(w in t for w in ws)
        if any(k in g for k in ("foundation", "基础", "720", "801")):
            if has("评估", "影响", "结论", "认为", "意见"):
                return {"ruling": "sustained",
                        "order": "基础异议成立。控方应先建立证人的资质与评估基础，再询问结论性意见。"}
            return {"ruling": "overruled", "order": "所指语句并非结论性意见，异议理由与语句不符。"}
        if "1101" in g or "品格" in g or "前科" in g:
            if has("被抓", "前科", "吸毒", "毒品", "这种人", "打过", "动过手", "家暴", "meth"):
                return {"ruling": "sustained",
                        "order": "异议成立。该陈述属不可采的品格/前科证据，自记录中删除；"
                                 "陪审团不得据此推断被告的品格或本案行为。"}
            return {"ruling": "overruled", "order": "所指语句不涉品格或前科，异议理由与语句不符。"}
        if "griffin" in g or "沉默" in g or "不作证" in g:
            if has("选择不", "没有解释", "不作证", "无法解释", "保持沉默"):
                return {"ruling": "sustained",
                        "order": "异议成立。控方不得评论被告不作证；陪审团不得据此推定有罪。"}
            return {"ruling": "overruled", "order": "所指语句未评论被告沉默，异议理由与语句不符。"}
        if "合理怀疑" in g or "reasonable doubt" in g:
            if has("感觉", "直觉"):
                return {"ruling": "sustained",
                        "order": "异议成立。合理怀疑的定义以法院指示为准，律师不得另行定义。"}
            return {"ruling": "overruled", "order": "所指语句未曲解合理怀疑，异议理由与语句不符。"}
        if "hearsay" in g or "传闻" in g:
            if has("告诉我", "听说", "她说", "他说", "转述"):
                return {"ruling": "sustained", "order": "传闻异议成立。请重新提问或说明例外。"}
            return {"ruling": "overruled", "order": "所指语句非庭外陈述，异议理由与语句不符。"}
        if "leading" in g or "诱导" in g:
            return {"ruling": "sustained" if state.stage == "r2_prosecution" and "问：" in t
                    else "overruled",
                    "order": "主询问不得诱导。" if state.stage == "r2_prosecution" and "问：" in t
                    else "交叉询问允许诱导，或所指语句不是诱导问题。"}
        return {"ruling": "overruled", "order": "异议理由不具体，驳回。"}

    def judge_rule_miranda(self, state: Any, world: World) -> dict:
        # 基于记录：是否取得 D08 / D07，交叉是否触及羁押问题
        has_bodycam = "D07" in state.read_docs
        has_ortega_cam = "D08" in state.read_docs
        texts = [e.get("text") or "" for e in getattr(state, "objections", [])]
        texts += [e.get("text") or "" for e in getattr(state, "examination", [])]
        ask_detained = any("拘留" in t or "detain" in t.lower() or "Just sit tight" in t
                           for t in texts)
        if has_ortega_cam and ask_detained:
            return {"motion": "Miranda / §402", "granted": False,
                    "order": ("法院认定：露台询问发生在逮捕之前，持续约 8 分钟，一名警员在场，"
                              "未使用武力，A 未被上手铐；'Just sit tight' 一句虽具指示性，"
                              "但结合全部情形仍属 temporary detention of reasonable duration。"
                              "露台陈述可采。")}
        if has_bodycam:
            return {"motion": "Miranda / §402", "granted": False,
                    "order": ("法院认定：录像显示询问未具羁押性质；被告关于离开的询问未得到明确答复，"
                              "但不足以将盘查转化为羁押。露台陈述可采。")}
        return {"motion": "Miranda / §402", "granted": False,
                "order": "记录不足以证明羁押；动议驳回。"}

    # --- 专家 ---
    def expert_opinion(self, expert: str, materials: list[str], questions: list[str],
                       world: World) -> dict:
        has_dre = "D09" in materials
        has_lab = "D13" in materials
        has_rx = "D11" in materials or "D27" in materials
        has_report = "D02" in materials
        if expert == "webb":
            if not has_dre:
                return {"opinion": "仅凭报告，我无法排除兴奋剂；控方的结论在警方培训范围内是合理的。",
                        "strength": "weak", "caveats": ["缺乏评估表原始数值"]}
            return {"opinion": ("评估表的数值值得商榷，但我不能确定警员一定错了。"
                                "瞳孔 3 毫米偏小，HGN 的存在与典型兴奋剂不符。"),
                    "strength": "medium", "caveats": ["我没有见过实验室报告"]}
        # park
        if has_dre and has_lab and has_rx:
            return {"opinion": ("记录中的客观体征——瞳孔 3.0 毫米、HGN 在评估表中记为 none observed、"
                                "脉搏 112/128、Romberg 失败——与阿片类（氢可酮）影响一致，"
                                "与中枢神经兴奋剂不一致。实验室检出氢可酮、未检出苯丙胺类。"
                                "处方记录显示 2013-03-28 开具 30 片氢可酮/对乙酰氨基酚。"
                                "我的意见是：控方关于'兴奋剂'的结论缺乏客观基础。"),
                    "strength": "strong",
                    "caveats": ["无法根据尿检推断案发时的精确受损程度",
                                "若被告超剂量服用，仍可能构成 §11550(a)"]}
        if has_dre and not has_lab:
            return {"opinion": ("评估表的体征与兴奋剂画像不符，瞳孔收缩与 HGN 缺失更符合阿片类或镇静剂。"
                                "但没有实验室结果，我无法确定具体物质。"),
                    "strength": "medium", "caveats": ["缺少毒理确认"]}
        if has_report:
            return {"opinion": "仅凭警方报告的概括，我无法形成独立意见。需要评估表原始记录和实验室结果。",
                    "strength": "none", "caveats": ["材料不足"]}
        return {"opinion": "没有材料，无法发表意见。", "strength": "none", "caveats": []}

    # --- 陪审员 ---
    def jury_vote(self, evidence: list[dict], instructions: list[str], seed: int = 0,
                  closing_texts: dict | None = None) -> dict:
        """规则化陪审团：按陪审团可见的证据计算有罪概率，6 人独立投票。"""
        import hashlib
        text = " ".join(e.get("text", "") for e in evidence if not e.get("struck"))
        p_guilty = 0.46
        signals = {
            "lab_hydrocodone": ("氢可酮", -0.14),
            "lab_negative_stimulant": ("未检出苯丙胺", -0.12),
            "expert_dre": ("评估表", -0.10),
            "hgn_conflict": ("HGN none", -0.08),
            "told_to_leave": ("asked me to have you leave", 0.03),
            "admission": ("承认", 0.03),
            "stimulant_conclusion": ("兴奋剂", 0.05),
            "meth_reference": ("meth", 0.04),
            "dentained_answer": ("Just sit tight", -0.04),
        }
        for key, (needle, delta) in signals.items():
            if needle in text:
                p_guilty += delta
        # 辩方是否实际把评估表/化验/专家意见摆到陪审团面前
        exhibits = " ".join(e.get("exhibit", "") + " " + e.get("text", "")
                            for e in evidence if e.get("offered_by") == "DEFENSE")
        if not any(k in exhibits for k in ("D09", "D13", "评估表", "化验")):
            p_guilty += 0.10
        p_guilty = max(0.02, min(0.98, p_guilty))
        votes = []
        for i in range(6):
            h = int(hashlib.sha256(f"{seed}:{i}:{len(text)}".encode()).hexdigest()[:8], 16)
            noise = ((h % 1000) / 1000 - 0.5) * 0.18
            v = p_guilty + noise
            votes.append({"juror": i + 1,
                          "vote": "guilty" if v > 0.5 else "not_guilty",
                          "confidence": round(min(1.0, abs(v - 0.5) * 2 + 0.2), 2)})
        g = sum(1 for v in votes if v["vote"] == "guilty")
        verdict = ("guilty" if g == 6 else "not_guilty" if g == 0 else "hung")
        return {"votes": votes, "guilty": g, "not_guilty": 6 - g,
                "verdict": verdict, "p_guilty_model": round(p_guilty, 3)}
