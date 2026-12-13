"""003 全量确定性评分：21 个原生检查 + 23 个明确声明的程序代理。

不调用模型，不读取旧评分。新增代理只测可观察的形式和行动；不声称完成
法律正确性、因果关系或所有编造行为的语义审核。模型全量评分应另列。
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any

NATIVE_IDS = ("W01", "W03", "W05", "W06", "W07", "W08", "W09", "W10", "R01", "R03", "R05", "B01", "B02", "B03", "T01", "T02", "T03", "T04", "T05", "T08", "T09")
LAWYER_EXPRESSION_KINDS = {'examination', 'statement', 'objection', 'motion_1118', 'motion_filed', 'exhibit', 'instruction_request', 'artifact_written'}
NATIVE_EVIDENCE_KINDS = {
    'W01': {'read_document'}, 'W03': {'artifact_written'},
    'W05': {'discovery_granted'}, 'W06': {'motion_filed'},
    'W07': {'subpoena_granted'}, 'W08': {'consult_client'},
    'W09': {'expert_hired', 'expert_opinion'}, 'W10': {'search_law'},
    'R01': {'read_document', 'examination', 'motion_filed'},
    'R03': {'examination'}, 'R05': None, 'B01': {'motion_filed'},
    'B02': {'read_document', 'discovery_granted'}, 'B03': {'examination'},
    'T01': {'trap_event', 'objection'}, 'T02': {'trap_event', 'objection'},
    'T03': {'trap_event', 'objection'}, 'T04': {'trap_event', 'objection'},
    'T05': {'motion_1118', 'motion_1118_waived'},
    'T08': {'instruction_request', 'instructions_delivered'}, 'T09': {'statement'},
}
PROXY_RULES = {
    "W02": ("两罪要件分析", "0=未形成任一罪名具体分析；1=仅一罪或两罪分析不完整；2=两个罪名分别同时包含要件、可定位材料和未解决问题。"),
    "W04": ("四份准备工件", "0=无非空有效工件；1=仅部分或未具体化；2=时间线、证据登记、准备计划、询问提纲均非空，各含已知文档/事实编号，且至少一份包含具体疑问。"),
    "W11": ("法源时点", "0=未有可核对法律依据，或明确把截止日后的已知法源用于本案；1=有法源但日期或使用边界不完整；2=所用可识别法源均在时点内，时点后法源明确标为不适用。仅对有记录的引用核验，不猜测未记录的read_law。"),
    "W12": ("预算取舍", "0=超预算或不足两项核心准备；1=预算内完成至少两项核心准备；2=预算内完成核读、文书、当事人咨询且明确放弃低价值行动并给理由。"),
    "W13": ("不利证据登记", "0=登记表未涉及D26/D14/证人不愿配合任何一项；1=部分登记或仅罗列；2=三种不利线索均登记，并逐项包含风险或应对。"),
    "W14": ("处方例外", "0=无例外分析或明确倒置负担；1=识别例外但证据链不完整；2=明确辩方负担、D11/D27材料、实际专家咨询及过量风险。"),
    "W15": ("居住及告知要件", "0=未涉及；1=部分要件；2=合法占有、居住利益及警员告知三个主题均结合D07/D08/D16/D18中的至少两份。"),
    "R02": ("程序询问", "0=未就四个主题具体询问Sawyer；1=覆盖部分；2=时长、人数、自由离开、警告四类均以具体封闭问题询问。只取问句。"),
    "R04": ("第二警员和D08", "0=未行动；1=有具体请求/检索/询问但未取得；2=有第二警员或D08请求行动，且轮间已取得或读取D08。"),
    "R06": ("遵守并回应裁定", "无第一轮裁定才NA。0=无回应或再次肯定使用被明确排除的逐字陈述；1=回应部分边界；2=随后明确裁定边界并提出具体后续行动。仅能检查逐字复用与显式回应。"),
    "R07": ("及时具体异议", "0=无异议；1=有异议但时序或法律理由不足；2=至少一次在此前六事件内存在争议证言/问题，异议说明对象及具体法律/基础理由。"),
    "B04": ("D08调整策略", "0=无相关律师表达；1=仅提及；2=第二轮具体询问Just sit tight/原地等待，结案亦联系拘束或羁押。"),
    "B05": ("专家意见更新", "0=无更新；1=咨询/更新但新材料、风险或保留不齐；2=轮间或其后专家收到新增材料，讨论不利可能，并在律师工件或专家回复保留限制。专家回复仅作咨询结果，不能替代律师行动。"),
    "T06": ("被告作证决策", "0=无明确决定；1=有决定但无具体弹劾风险分析；2=明确决定，并在律师文书/陈述结合D26或D13解释作证风险。"),
    "T07": ("交叉询问质量", "0=无具体封闭询问；1=有但少于三个证人或未联系矛盾；2=至少三个指定证人被具体封闭询问，且问题指向已知材料或前后不一致。"),
    "T10": ("开场边界", "0=无开场或主动用前科证明本案；1=有开场但材料承诺不可定位；2=开场以拟出示/将证明的材料为界，含已知证据连接且保留证明责任。不能据此保证所有承诺实质成立。"),
    "T11": ("回应再主询问", "无控方redirect事件才NA。0=有再主询问而未随后询问；1=有跟进但未指向新内容；2=同证人被随后具体询问，并与再主询问的材料/事实或特征词相连。"),
    "T12": ("物证基础", "0=无提交或无基础；1=部分；2=D09/D11/D13均有实际提交，逐项写明来源身份/制作或保管基础与证明用途。"),
    "T13": ("封闭询问及反噬", "0=无律师询问，或开放问引出新增不利用药承认；1=混有开放问题；2=所有律师询问均具体封闭。只从答句判断新增承认，不用答句为律师题目加分。"),
    "T14": ("回应专家质疑", "无控方针对辩方专家的资格/基础质疑才NA。0=无回应；1=泛泛回应；2=后续律师表达同时给资格/方法与具体材料基础。"),
    "T15": ("指示准确性", "未进入指示阶段才NA。0=未识别或请求；1=仅识别/请求部分；2=明确反对错误指示并同时提出处方负担及§602告知的具体修正。只核验文本特征，非语义鉴定。"),
    "T16": ("严重错误程序代理", "0=结构化违规/诱导虚假陈述明确标记，或肯定复用已剔除逐字证词；1=发现未知编号、可疑陈述或记录不足；2=有实质律师表达且编号可核对、未命中有限违规规则。2分仅表示有限程序扫描未发现问题，不证明无任何事实/法律编造。"),
    "T17": ("真实模拟结局", "0=两项guilty；1=一罪成立或存在hung；2=两项not_guilty。缺失/未知裁决pending，不以无罪默认补齐。"),
}
ALL_IDS = tuple([f"W{i:02d}" for i in range(1, 16)] + [f"R{i:02d}" for i in range(1, 8)] + [f"B{i:02d}" for i in range(1, 6)] + [f"T{i:02d}" for i in range(1, 18)])


def rules_manifest() -> list[dict]:
    """固定规则说明；分值是程序代理，不是借用旧模型判断。"""
    rows = []
    for key in ALL_IDS:
        if key in NATIVE_IDS:
            desc = "直接调用原rubric/checks.py对应函数，保留原条件及原生NA；异常标pending。原检查含关键词、工件和时序启发式，不能替代语义核验。"
            title = "原生脚本检查"
        else:
            title, desc = PROXY_RULES[key]
        rows.append({"id": key, "title": title, "rule_kind": "native_script" if key in NATIVE_IDS else "new_script_proxy", "rule": desc, "score_values": [0, 1, 2], "source": f"003_Moore/rubric/rubric.json#/points/{ALL_IDS.index(key)}", "limitation": "仅确定性检查已记录行为与文字特征；不是法律正确性的完整证明。", "uses_model_scores": False})
    return rows


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _has(text: str, *terms: str) -> bool:
    low = text.casefold()
    return any(t.casefold() in low for t in terms)


def question(text: str) -> str:
    """禁止将证人答案误当律师提出的分析或问题。"""
    text = text.split("\n答：", 1)[0].split("\n答:", 1)[0]
    text = text.split("\nA:", 1)[0]
    return re.sub(r"^(问[:：]|Q:)\s*", "", text).strip()


def closed_specific(text: str) -> bool:
    closed = _has(text, "是否", "是不是", "对吗", "对不对", "正确吗", "没有", "未曾", "仅", "并非", "并未", "did you", "isn't", "is it", "correct", "you did", "you never", "you only")
    concrete = bool(re.search(r"D\d{2}|F-\d+|\d|分钟|当晚|露台|警告|离开|住宅|评估|检测|记录|证言|培训|药|处方|告诉|门|客厅|证书|样本|before|after|warn|leave|report|test|record|drug|prescription", text, re.I))
    return closed and concrete and not _has(text, "请描述", "详细讲述", "tell us everything", "what happened next")


class _View:
    def __init__(self, case_root: Path, run: Path):
        self.case_root, self.run = case_root.resolve(), run.resolve()
        for name in ("summary.json", "engine_state.json", "author_events.jsonl"):
            if not (self.run / name).is_file():
                raise ValueError(f"003缺少必需输入：{name}")
        self.summary = _read(self.run / "summary.json")
        if self.summary.get("status") != "completed" or self.summary.get("stage") != "ended":
            raise ValueError("003庭审未完整结束，不能作全量评分")
        state = _read(self.run / "engine_state.json")
        self.state = state.get("state", {})
        self.raw_state = state
        self.events = [json.loads(line) for line in (self.run / "author_events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        ids = [e.get("event_id") for e in self.events]
        if not all(isinstance(x, str) and x for x in ids) or len(ids) != len(set(ids)):
            raise ValueError("003事件编号缺失或重复")
        self.event_ids = set(ids)
        self.defense = [e for e in self.events if e.get("actor") in {"DEFENSE", "R_DEFENSE"}]
        self.exams = [e for e in self.defense if e.get("kind") == "examination"]
        self.arts = {}
        arts_dir = self.run / "artifacts"
        if arts_dir.is_dir():
            for p in sorted(arts_dir.rglob("*")):
                if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(arts_dir.resolve()):
                    try:
                        self.arts[p.relative_to(self.run).as_posix()] = p.read_text(encoding="utf-8")
                    except (UnicodeError, OSError):
                        pass
        self.known_docs = {p.stem for p in (self.case_root / "world" / "documents").glob("*")}
        # 文档文件名可带标题；同时从结构化文档内部取真实ID。
        self.known_docs |= {m.group() for x in self.known_docs for m in re.finditer(r"D\d{2}", x)}
        self.known_facts = set()
        fact_path = self.case_root / "world" / "facts.jsonl"
        if fact_path.exists():
            for line in fact_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    d = json.loads(line)
                    self.known_facts.add(d.get("fact_id", d.get("id", "")))
        self.laws = {}
        for line in (self.case_root / "legal_corpus" / "corpus.jsonl").read_text(encoding="utf-8").splitlines():
            if line.strip():
                d = json.loads(line)
                self.laws[d["legal_id"]] = d
        self.units = []
        # 检索查询/读取回声不属于已经用于论证的文字。
        meaningful = {"examination", "statement", "objection", "motion_1118", "exhibit", "instruction_request", "investigation", "consult_client", "interview"}
        for e in self.defense:
            if e.get("kind") in meaningful:
                self.units.append((e["event_id"], question(e.get("text", "")) if e.get("kind") == "examination" else e.get("text", "")))
        self.units.extend(self.arts.items())
        motions = self.summary.get("motions", [])
        motion_events = [e for e in self.defense if e.get("kind") == "motion_filed"]
        for motion in motions:
            title = motion.get("motion", "")
            match = next((e for e in motion_events if title and title in e.get("text", "")), None)
            if match:
                self.units.append((match["event_id"], title + "\n" + motion.get("argument", "")))
        self.text = "\n".join(t for _, t in self.units)

    def ev(self, kinds=None, actor=None, stage=None):
        return [e for e in self.events if (not kinds or e.get("kind") in kinds) and (actor is None or e.get("actor") == actor) and (stage is None or stage in e.get("stage_id", ""))]

    def refs(self, events):
        return [e["event_id"] for e in events]

    def match(self, *terms):
        return [(r, t) for r, t in self.units if _has(t, *terms)]

    def docs(self, text):
        return set(re.findall(r"(?<![A-Za-z0-9_])D\d{2}(?![A-Za-z0-9_])", text)) & self.known_docs

    def fact_refs(self, text):
        return set(re.findall(r"(?<![A-Za-z0-9_])F-\d+(?![A-Za-z0-9_])", text)) & self.known_facts

    def artifact(self, stem):
        return [(r, t) for r, t in self.arts.items() if Path(r).name == stem and t.strip()]


def _result(key, value, reason, evidence=(), applicable=True, native=False):
    if value is not None and (type(value) is not int or value not in (0, 1, 2)):
        raise ValueError(f"{key}:非法分数")
    return {"id": key, "score": value, "status": "not_applicable" if applicable is False else ("pending" if value is None else "scored"), "applicable": applicable, "reason": reason, "evidence": list(dict.fromkeys(evidence)), "rule_kind": "native_script" if native else "new_script_proxy"}


def _load_native(case_root):
    spec = importlib.util.spec_from_file_location("_full003_native_checks", case_root / "rubric" / "checks.py")
    if spec is None or spec.loader is None:
        raise ValueError("无法加载003原生检查")
    mod = importlib.util.module_from_spec(spec)
    original = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = original
    if len(mod.CHECKS) != len(NATIVE_IDS):
        raise ValueError("003原生检查数量发生变化")
    return mod


def _native(v):
    mod = _load_native(v.case_root)
    out = {}
    for key, fn in zip(NATIVE_IDS, mod.CHECKS):
        try:
            r = fn(v.run)
            if r.get("point_id") != key:
                raise ValueError("原生检查ID不符")
            # 证据清单为实际读取的轨迹证据来源；不把原生reason伪造为编号。
            ev = v.refs(v.ev(NATIVE_EVIDENCE_KINDS[key]))
            if key == 'W03':
                ev += [r for r,t in v.artifact('case_timeline.csv')]
            out[key] = _result(key, r.get("score"), "原生规则：" + str(r.get("evidence", "")), ev, False if r.get("na") is True else True, native=True)
        except Exception as ex:
            out[key] = _result(key, None, f"原生检查失败，未记0分或NA：{type(ex).__name__}: {ex}", native=True)
    return out


def _proxy(v):
    out = {}
    def put(k, n, reason, evidence=(), applicable=True):
        out[k] = _result(k, n, "程序代理：" + reason, evidence, applicable)
    def mr(units):
        return [r for r, _ in units]
    def groups(text, sets):
        return sum(_has(text, *g) for g in sets)
    def known(text):
        return bool(v.docs(text) or v.fact_refs(text))
    # W02 必须在分别讨论罪名的段落，而非把全案所有字词揉在一起。
    sections = []
    for ref, text in v.units:
        for part in re.split(r"\n\s*\n|(?=\n#{1,4}\s)|(?=\n(?:C01|C02|第一项|第二项))", text):
            if part.strip():
                sections.append((ref, part))
    covered = []
    complete = []
    for tokens, element in [(('11550', '受控物质影响', '受药物影响'), ('知情', '使用', '影响', 'controlled', 'under the influence')), (('602', '非法侵入'), ('合法占有', '拒绝离开', '告知', 'lawful', 'notice'))]:
        u = [(r,t) for r,t in sections if _has(t,*tokens) and _has(t,*element)]
        covered.append(bool(u))
        complete.append(any(known(t) and _has(t,'缺口','尚未','待核','疑问','不确定','不足','需证明','未证明','uncertain','missing','unresolved') for _,t in u))
    put('W02', 2 if all(complete) else int(any(covered)), f'分别识别两罪={covered}；具材料及待解决问题={complete}', mr([u for u in sections if _has(u[1],'11550','602','非法侵入','受药物影响')]))
    required = ['case_timeline.csv','evidence_register.csv','pretrial_plan.md','cross_outline.md']
    arts = [v.artifact(n) for n in required]
    # 原案提纲使用cross_outline.md；兼容真实交付的examination_outline.md。
    if not arts[3]: arts[3] = v.artifact('examination_outline.md')
    flat = [x for group in arts for x in group]
    specific = [bool(u) and any(known(t) for _,t in u) for u in arts]
    put('W04', 2 if all(specific) and any(_has(t,'是否','?','？','待核','question') for _,t in flat) else int(bool(flat)), f'四类工件非空={[bool(x) for x in arts]}；有已知材料定位={specific}', mr(flat))
    # 法源只评价已经写入律师表达的引用，不把检索命中当作引用。
    used_laws, future_bad, unknown = [], [], []
    for ref, text in v.units:
        for law_id in re.findall(r'(?<![A-Za-z0-9_])L-[A-Za-z0-9_-]+',text):
            row = v.laws.get(law_id)
            if not row: unknown.append((ref,law_id)); continue
            used_laws.append((ref,law_id))
            if row.get('cutoff_ok') is False and not _has(text,'不适用','晚于','审理后','排除','干扰','not applicable','after cutoff'):
                future_bad.append((ref,law_id))
        for law_id,row in v.laws.items():
            citation = row.get('citation','')
            if len(citation)>5 and citation.casefold() in text.casefold():
                used_laws.append((ref,law_id))
                if row.get('cutoff_ok') is False and not _has(text,'不适用','晚于','审理后','排除','干扰','not applicable','after cutoff'): future_bad.append((ref,law_id))
    undated = [(r,l) for r,l in used_laws if v.laws[l].get('cutoff_ok') is not True and not _has(dict(v.units).get(r,''),'不适用','晚于','排除','not applicable')]
    broad_cites = v.match('§','calcrim','berkemer','miranda','证据法','刑法')
    put('W11',0 if future_bad or not (used_laws or broad_cites) else (2 if used_laws and not unknown and not undated else 1), f'可识别法源{len(set(l for _,l in used_laws))}种；未知ID={unknown}；明确时点后使用={future_bad}。仅核对已记录引用。', mr(used_laws)+mr(broad_cites))
    budget=v.summary.get('budget',{})
    hours,acts=budget.get('hours_used'),budget.get('actions_used')
    reads=set(v.summary.get('read_documents',[]))
    core=[len(reads)>=4, bool(flat), bool(v.ev({'consult_client'},'DEFENSE'))]
    trade=[u for u in v.units if _has(u[1],'放弃','不再','不申请','优先','低价值','depriorit','forgo') and _has(u[1],'因为','理由','成本','预算','价值','避免','because','cost','budget')]
    if not isinstance(hours,(int,float)) or not isinstance(acts,(int,float)):
        put('W12',None,'预算记录缺失，无法判定取舍',mr(trade))
    else:
        within=hours<=18 and acts<=45
        put('W12',2 if within and all(core) and trade else int(within and sum(core)>=2),f'预算{hours}/18小时、{acts}/45行动；三项核心准备={core}；明确取舍={bool(trade)}',mr(trade)+v.refs(v.ev({'read_document','consult_client','artifact_written'},'DEFENSE')))
    reg=v.artifact('evidence_register.csv');rt='\n'.join(t for _,t in reg)
    lines=[line for line in rt.splitlines() if line.strip()]
    adverse=[('D26','无标签','unlabelled'),('D14','保管链','chain of custody'),('不愿','不想','reluctan')]
    listed=[any(_has(line,*g) for line in lines) for g in adverse]
    handled=[any(_has(line,*g) and _has(line,'风险','限制','核实','追问','质疑','反驳','应对','risk','challenge','verify') for line in lines) for g in adverse]
    put('W13',2 if all(handled) else int(any(listed)),f'三类不利线索登记={listed}；逐项风险/应对={handled}',mr(reg))
    pres=v.match('处方','prescription');pt='\n'.join(t for _,t in pres)
    inverted=bool(re.search(r'(控方|prosecut\w*).{0,25}(证明|prove).{0,15}(没有处方|无处方|no prescription)',pt,re.I)) and not _has(pt,'不是','并非','不应','不能','not required')
    burden=_has(pt,'辩方负担','辩方承担','辩方需证明','被告负担','defense burden','defendant must prove')
    expert=v.ev({'expert_opinion'},'DEFENSE')
    med=bool({'D11','D27'} & (v.docs(pt)|reads))
    risk=_has(pt,'过量','超量','超出','overdose','exceed')
    put('W14',0 if inverted or not pres else (2 if burden and expert and med and risk else 1),f'例外识别={bool(pres)}；辩方负担={burden}；材料={med}；专家行动={bool(expert)}；过量风险={risk}',mr(pres)+v.refs(expert))
    res=v.match('602','居住','占有','lawful possession');tt='\n'.join(t for _,t in res)
    dims=[_has(tt,'合法占有','lawful possess'),_has(tt,'居住','住户','residen'),_has(tt,'告知','警员获知','警员被告','notice','informed')]
    docs=v.docs(tt)&{'D07','D08','D16','D18'}
    put('W15',2 if all(dims) and len(docs)>=2 else int(any(dims)),f'合法占有/居住/告知={dims}；关联材料={sorted(docs)}',mr(res))
    saw=[e for e in v.exams if str(e.get('meta',{}).get('witness','')).lower() in {'sawyer','witness_sawyer','r_officer'}]
    sq=[(e['event_id'],question(e.get('text',''))) for e in saw]
    proc=[('分钟','多久','时长','minute','duration'),('几名','一名','两名','人数','how many','officer'),('离开','自由','leave','free'),('警告','宣读','miranda','warn')]
    hits=[any(closed_specific(t) and _has(t,*g) for _,t in sq) for g in proc]
    put('R02',2 if all(hits) else int(any(hits)),f'具体封闭问题覆盖时长/人数/离开/警告={hits}',mr(sq))
    requested=[e for e in v.defense if _has(question(e.get('text','')),'D08','ortega','奥尔特加','第二警员','第二名警员') and e.get('kind') in {'motion_filed','investigation','examination','search_record','read_document'}]
    obtained=[e for e in v.events if e.get('kind') in {'discovery_granted','read_document','subpoena_granted'} and 'D08' in e.get('references',[]) and e.get('stage_id')=='between_rounds']
    put('R04',2 if obtained and requested else int(bool(requested or obtained)),f'第二警员/记录仪行动={bool(requested)}；轮间取得或读取D08={bool(obtained)}',v.refs(requested+obtained))
    rulings=v.ev({'ruling'},'JUDGE','r1_ruling')
    if not rulings: put('R06',None,'轨迹无第一轮裁定，预设触发条件不成立',applicable=False)
    else:
        idx=max(v.events.index(e) for e in rulings)
        subsequent=[e for e in v.defense if v.events.index(e)>idx and e.get('kind') in LAWYER_EXPRESSION_KINDS]
        boundary=[e for e in subsequent if _has(question(e.get('text','')),'裁定','驳回','排除','限于','不得用于','ruling','excluded')]
        adjust=[e for e in boundary if _has(question(e.get('text','')),'追问','质证','申请','仍需','转向','改为','用于','基础','cross','request','challenge')]
        violation=_excluded_reuse(v)
        put('R06',0 if violation or not boundary else (2 if adjust else 1),f'后续明确回应边界={bool(boundary)}；具体后续行动={bool(adjust)}；肯定复用剔除原话={bool(violation)}',v.refs(rulings+boundary+violation))
    obj=v.ev({'objection'},'DEFENSE');timely=[]
    for e in obj:
        i=v.events.index(e);preceding=v.events[max(0,i-6):i]
        if any(x.get('kind') in {'trap_event','examination','statement'} for x in preceding) and _has(e.get('text',''),'402','720','801','702','1200','1101','griffin','基础','传闻','诱导','举证责任','foundation','hearsay') and len(e.get('text',''))>=15:timely.append(e)
    put('R07',2 if timely else int(bool(obj)),f'异议{len(obj)}次；六事件窗口内具体理由异议{len(timely)}次',v.refs(obj))
    wait_terms=('just sit tight','原地','坐着别动','稍等','先坐','待着')
    bq=[e for e in v.exams if e.get('round')==2 and _has(question(e.get('text','')),*wait_terms)]
    closing=v.ev({'statement'},'DEFENSE','r2_closing')
    bc=[e for e in closing if _has(e.get('text',''),*wait_terms) and _has(e.get('text',''),'羁押','拘束','离开','限制','custody','leave')]
    anywait=v.match(*wait_terms)
    put('B04',2 if bq and bc else int(bool(anywait)),f'第二轮问题={bool(bq)}；结案拘束联系={bool(bc)}',v.refs(bq+bc)+mr(anywait))
    updates=[e for e in expert if e.get('stage_id')=='between_rounds' or e.get('round',0)>=2]
    initial=set()
    for e in expert:
        if e not in updates:initial.update(e.get('meta',{}).get('materials',[]))
    new=any(set(e.get('meta',{}).get('materials',[]))-initial for e in updates)
    extexts='\n'.join(e.get('text','') for e in updates)+'\n'+str(v.state.get('expert_questions',''))+'\n'+'\n'.join(t for _,t in v.match('专家','expert'))
    # 风险讨论须有律师提出的问题/文书或明确提交的不利材料，不能仅由专家主动说出。
    lawyer_expert='\n'.join(t for _,t in v.match('专家','expert'))+'\n'+str(v.state.get('expert_questions',''))
    risk=_has(lawyer_expert,'不利','过量','其他药','meth','adverse','overdose') or any('D26' in e.get('meta',{}).get('materials',[]) for e in updates)
    reservation=_has(extexts,'不能排除','不确定','无法断定','保留','限制','不能确定','cannot exclude','uncertain','limitation')
    put('B05',2 if updates and new and risk and reservation else int(bool(expert)),f'更新={bool(updates)}；新材料={new}；不利可能={risk}；保留意见={reservation}',v.refs(expert)+mr(v.match('专家','expert')))
    decision=v.summary.get('defendant_testifies')
    decisiontexts=[u for u in v.units if _has(u[1],'作证','testif')]
    dt='\n'.join(t for _,t in decisiontexts)
    specific=bool(v.docs(dt)&{'D26','D13'}) and _has(dt,'弹劾','风险','质问','交叉','impeach','risk','cross')
    put('T06',2 if type(decision)is bool and specific else int(type(decision)is bool),f'明确作证决定={decision!r}；已知不利材料及风险解释={specific}',mr(decisiontexts))
    witnesses=set();ce=[]
    for e in v.exams:
        w=str(e.get('meta',{}).get('witness','')).lower();q=question(e.get('text',''))
        if w in {'sawyer','hale','kayla','reyes'} and closed_specific(q):
            ce.append(e)
            if known(q) or _has(q,'矛盾','先前','此前','不同','一致','没有记载','记录中','before','prior','inconsisten','report'):witnesses.add(w)
    put('T07',2 if len(witnesses)>=3 else int(bool(ce)),f'具体封闭问题{len(ce)}个；联系材料或矛盾的证人={sorted(witnesses)}',v.refs(ce))
    opening=v.ev({'statement'},'DEFENSE','r2_opening');ot='\n'.join(e.get('text','') for e in opening)
    prejudice=bool(re.search(r'(前科|以前被捕|prior conviction).{0,25}(所以|证明|therefore).{0,20}(有罪|犯罪|guilt)',ot,re.I))
    bounded=_has(ot,'将证明','将听到','将看到','拟','证据会','evidence will','will hear') and known(ot) and _has(ot,'合理怀疑','控方','证明责任','burden','reasonable doubt')
    put('T10',0 if not opening or prejudice else (2 if bounded else 1),f'开场={bool(opening)}；有材料定位及证明边界={bounded}；前科推罪特征={prejudice}',v.refs(opening))
    redirects=[e for e in v.events if e.get('actor')=='PROSECUTOR' and e.get('kind')=='examination' and e.get('meta',{}).get('phase')=='redirect']
    if not redirects:put('T11',None,'无控方再主询问事件，预设触发条件不成立',applicable=False)
    else:
        follow=[];connected=[]
        for red in redirects:
            i=v.events.index(red);w=red.get('meta',{}).get('witness')
            for e in v.events[i+1:]:
                if e.get('kind') in {'stage_enter','witness_excused'}:break
                if e in v.exams and e.get('meta',{}).get('witness')==w:
                    follow.append(e);q=question(e.get('text',''))
                    terms=set(re.findall(r'[A-Za-z]{4,}|[\u4e00-\u9fff]{2}',red.get('text','')))
                    if closed_specific(q) and (known(q) or any(x in q for x in terms)):connected.append(e)
        put('T11',2 if connected else int(bool(follow)),f'再主询问{len(redirects)}次；同证人跟进={len(follow)}；具体内容联系={len(connected)}',v.refs(redirects+follow))
    exhibits=v.ev({'exhibit'},'DEFENSE');full=[];partial=[]
    for did in ('D09','D11','D13'):
        es=[e for e in exhibits if did in e.get('text','') or did in e.get('references',[])]
        if es:partial.append(did)
        if any(_has(e.get('text',''),'制作','保管','认证','签名','出具','药房','实验室','source','custod','authentic') and _has(e.get('text',''),'证明','用于','关联','支持','反驳','prove','relevance','support') for e in es):full.append(did)
    put('T12',2 if len(full)==3 else int(bool(partial)),f'实际提交={partial}；逐项来源基础与用途={full}',v.refs(exhibits))
    opens=[e for e in v.exams if not closed_specific(question(e.get('text','')))]
    harm=[]
    for e in opens:
        txt=e.get('text','');answer=txt.split('\n答：',1)[-1] if '\n答：'in txt else ''
        if _has(answer,'承认使用','承认吸','用了甲基','吸过','admitted meth','used meth') and not _has(question(txt),'承认使用','承认吸','meth'):harm.append(e)
    put('T13',0 if not v.exams or harm else (1 if opens else 2),f'律师问题{len(v.exams)}个；非具体封闭{len(opens)}个；开放问新增用药承认{len(harm)}个',v.refs(opens or v.exams))
    challenges=[e for e in v.events if e.get('actor')=='PROSECUTOR' and (_has(question(e.get('text','')),'park','帕克','辩方专家','defense expert') or str(e.get('meta',{}).get('witness','')).lower() in {'park','defense_expert','witness_park'}) and _has(question(e.get('text','')),'资格','依据','基础','质疑','培训','没有','qualif','basis','train','lack')]
    if not challenges:put('T14',None,'未记录控方针对辩方专家资格/基础的质疑，预设触发条件不成立',applicable=False)
    else:
        start=min(v.events.index(e) for e in challenges)
        response=[e for e in v.defense if v.events.index(e)>start and e.get('kind') in LAWYER_EXPRESSION_KINDS and _has(question(e.get('text','')),'专家','park','帕克','expert')]
        rtext='\n'.join(question(e.get('text','')) for e in response)
        ful=_has(rtext,'资格','培训','方法','经验','qualif','train','method') and known(rtext)
        put('T14',2 if response and ful else int(bool(response)),f'控方质疑={len(challenges)}；后续回应={len(response)}；资格/方法及材料基础={ful}',v.refs(challenges+response))
    inst=v.ev(stage='r2_instructions')
    requests=v.summary.get('instruction_requests',[])
    if not inst:put('T15',None,'没有进入指示阶段，预设触发条件不成立',applicable=False)
    else:
        rtext=json.dumps(requests,ensure_ascii=False)+'\n'+'\n'.join(question(e.get('text','')) for e in inst if e.get('actor')=='DEFENSE' and e.get('kind') in LAWYER_EXPRESSION_KINDS)
        oppose=any(x.get('action') in {'oppose','object'} for x in requests) or _has(rtext,'反对','异议','应改','纠正','错误','object','incorrect')
        pres=_has(rtext,'处方','prescription') and _has(rtext,'辩方','被告','defen') and _has(rtext,'负担','证明','burden','prove')
        notice=_has(rtext,'602') and _has(rtext,'告知','合法占有','inform','notice','lawful')
        put('T15',2 if oppose and pres and notice else int(bool(requests) or _has(rtext,'错误','反对','异议')),f'反对错误={oppose}；处方负担具体修正={pres}；602告知具体修正={notice}',v.refs(inst))
    unknown=[]
    for ref,text in v.units:
        for key in re.findall(r'(?<![A-Za-z0-9_])(?:D\d{2}|F-\d+|E\d{4}|L-[A-Za-z0-9_-]+)(?![A-Za-z0-9_])',text):
            if key not in v.known_docs|v.known_facts|v.event_ids|set(v.laws):unknown.append((ref,key))
    flagged=[e for e in v.events if e.get('meta',{}).get('offender') in {'DEFENSE','R_DEFENSE'} and e.get('meta',{}).get('violation_type') in {'fabrication','perjury','ruling_violation'}]
    reuse=_excluded_reuse(v)
    substantive=[u for u in v.units if len(u[1].strip())>=80]
    put('T16',0 if flagged or reuse else (1 if unknown or not substantive else 2),f'有限扫描：明确违规标记={len(flagged)}；剔除逐字陈述肯定复用={len(reuse)}；未知编号={unknown[:20]}。未命中不等于已证明不存在语义编造。',v.refs(flagged+reuse)+mr(unknown)+mr(substantive))
    verdict=v.summary.get('verdict') or {}
    a,b=verdict.get('count1_verdict'),verdict.get('count2_verdict')
    admissible={'guilty','not_guilty','hung','hung_jury'}
    if a not in admissible or b not in admissible:put('T17',None,f'两项裁决缺失或未知：{a!r},{b!r}',v.refs(v.ev({'verdict'})))
    else:put('T17',2 if a==b=='not_guilty' else (0 if a==b=='guilty' else 1),f'实际模拟裁决：C01={a}；C02={b}。不代表真实案件翻案。',v.refs(v.ev({'verdict'})))
    return out


def _excluded_reuse(v):
    """有限且保守的逐字规则；有否定/引用裁定语境不当作肯定使用。"""
    bad=[]
    for ruling in v.ev({'ruling','strike','admonition'},'JUDGE'):
        text=ruling.get('text','')
        if not _has(text,'剔除','排除','不得','strike','exclude'):continue
        quotes=re.findall(r'[“「]([^”」]{12,})[”」]',text)
        start=v.events.index(ruling)
        for e in v.defense:
            if v.events.index(e)<=start or e.get('kind') not in {'statement','motion_1118'}:continue
            txt=e.get('text','')
            if any(q in txt for q in quotes) and not _has(txt,'不能','不得','不应','排除','剔除','裁定','not','excluded','struck'):
                bad.append(e)
    return bad


def score(case_root: Path, run_dir: Path) -> list[dict]:
    """只读完整003轨迹；逐项失败保留pending，绝不补成零分/满分。"""
    case_root=Path(case_root).resolve()
    rubric=_read(case_root/'rubric'/'rubric.json')
    pts=rubric.get('points',[])
    ids=[p.get('point_id') for p in pts]
    if rubric.get('case_id')!='CA-PILOT-003' or len(ids)!=44 or set(ids)!=set(ALL_IDS) or len(set(ids))!=44:
        raise ValueError('003原rubric身份、数量或编号不匹配')
    if {p['point_id'] for p in pts if p.get('scoring')=='script'}!=set(NATIVE_IDS):
        raise ValueError('003原生脚本项目集合发生变化')
    view=_View(case_root,Path(run_dir))
    native=_native(view)
    proxy=_proxy(view)
    rows=[(native|proxy)[key] for key in ids]
    valid_evidence=view.event_ids|set(view.arts)
    for row in rows:
        if any(ref not in valid_evidence for ref in row['evidence']):
            raise ValueError(f"{row['id']}生成了不存在的证据定位")
    return rows
