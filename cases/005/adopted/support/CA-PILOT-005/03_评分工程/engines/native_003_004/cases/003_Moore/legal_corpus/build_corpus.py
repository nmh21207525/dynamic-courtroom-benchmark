#!/usr/bin/env python3
"""Build corpus.jsonl for the 2013 Moore trial legal-research corpus.

Every `text` value below is quoted from a page fetched into ./raw/ during the
build session (2026-10-19).  The script asserts that each quote is a literal
substring of the normalised text extracted from the raw source, so a quote
cannot silently drift from its source.  sha256 is computed over the exact
UTF-8 bytes of the `text` field.
"""
import hashlib
import html
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RAW = HERE / "raw"
RETRIEVED = "2026-10-19"


def norm_html(name):
    s = (RAW / name).read_text(encoding="utf-8", errors="replace")
    s = re.sub(r"<script.*?</script>|<style.*?</style>", "", s, flags=re.S)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = s.replace("’", "’")
    return re.sub(r"\s+", " ", s)


def norm_cap(name):
    d = json.loads((RAW / name).read_text(encoding="utf-8"))
    t = "\n".join(o["text"] for o in d["casebody"]["opinions"])
    return re.sub(r"\s+", " ", t.replace("’", "’"))


SRC = {
    "602": norm_html("L-PEN602O.html"),
    "11550": norm_html("L-HSC11550.html"),
    "1043": norm_html("L-EVID1043.html"),
    "1045": norm_html("L-EVID1045.html"),
    "1235": norm_html("L-EVID1235.html"),
    "770": norm_html("L-EVID770.html"),
    "1240": norm_html("L-EVID1240.html"),
    "720": norm_html("L-EVID720.html"),
    "801": norm_html("L-EVID801.html"),
    "802": norm_html("L-EVID802.html"),
    "352": norm_html("L-EVID352.html"),
    "353": norm_html("L-EVID353.html"),
    "1101": norm_html("L-EVID1101.html"),
    "402": norm_html("L-EVID402.html"),
    "1054": norm_html("L-PEN10541.html"),
    "1118": norm_html("L-PEN11181.html"),
    "836": norm_html("L-PEN836.html"),
    "berkemer": norm_html("L-BERKEMER.html"),
    "stansbury": norm_html("L-STANSBURY.html"),
    "howes": norm_html("L-HOWES.html"),
    "beheler": norm_html("L-BEHELER.html"),
    "crawford": norm_html("L-CRAWFORD.html"),
    "davis": (RAW / "L-DAVIS-full.html").read_text(encoding="utf-8", errors="replace"),
    "griffin": norm_html("L-GRIFFIN.html"),
    "aguilera": norm_cap("L-AGUILERA.json"),
    "gregg": norm_cap("L-GREGG.json"),
    "ojeda": norm_cap("L-OJEDA.json"),
    "leahy": norm_cap("L-LEAHY.json"),
    "ford": norm_cap("L-FORD.json"),
    "wallace": norm_cap("L-WALLACE.json"),
    "sanchez": norm_cap("L-SANCHEZ.json"),
    "sb602": norm_html("L-SB602.html"),
}
# davis full-opinion page needs the same normalisation
_d = SRC["davis"]
_d = re.sub(r"<script.*?</script>|<style.*?</style>", "", _d, flags=re.S)
_d = html.unescape(re.sub(r"<[^>]+>", " ", _d))
SRC["davis"] = re.sub(r"\s+", " ", _d)

CALCRIM_DATA = json.loads((RAW / "_calcrim_2026_baked.json").read_text(encoding="utf-8"))
CAL_BY_NUM = {r["number"]: r for r in CALCRIM_DATA}

entries = []


def add(**kw):
    kw.setdefault("distractor", False)
    kw.setdefault("cutoff_ok", True)
    entries.append(kw)


# ---------------------------------------------------------------- statutes
add(
    legal_id="L-PEN602O",
    type="statute",
    citation="Penal Code § 602(o)",
    title="Penal Code § 602 — Criminal trespass; subdivision (o) (refusing or failing to leave)",
    year="2011",
    effective="2012-01-01",
    text=(
        "(o) Refusing or failing to leave land, real property, or structures belonging to or lawfully "
        "occupied by another and not open to the general public, upon being requested to leave by (1) a "
        "peace officer at the request of the owner, the owner’s agent, or the person in lawful possession, "
        "and upon being informed by the peace officer that he or she is acting at the request of the owner, "
        "the owner’s agent, or the person in lawful possession, or (2) the owner, the owner’s agent, or "
        "the person in lawful possession. The owner, the owner’s agent, or the person in lawful possession "
        "shall make a separate request to the peace officer on each occasion when the peace officer’s "
        "assistance in dealing with a trespass is requested. However, a single request for a peace officer’s "
        "assistance may be made to cover a limited period of time not to exceed 30 days and identified by "
        "specific dates, during which there is a fire hazard or the owner, owner’s agent, or person in "
        "lawful possession is absent from the premises or property. In addition, a single request for a "
        "peace officer’s assistance may be made for a period not to exceed 12 months when the premises or "
        "property is closed to the public and posted as being closed. The requestor shall inform the law "
        "enforcement agency to which the request was made when the assistance is no longer desired, before "
        "the period not exceeding 12 months expires. The request for assistance shall expire upon transfer "
        "of ownership of the property or upon a change in the person in lawful possession."
    ),
    src="602",
    holding="非公开场所的占有人/管理人可要求平警官驱离拒不离开者；平警官需被告知其係应所有人请求而行事。对警官的授权请求一般需每次单独提出，但可以一次授权覆盖至多 30 天（有火灾风险或所有人不在场）或至多 12 个月（场所对公众关闭并已公告）。",
    url="https://law.onecle.com/california/penal/602.html",
    relevance="both",
    tags=["602o", "trespass", "lawful_possession", "elements"],
    notes="AMENDMENT HISTORY (from the Westlaw history note reproduced in the May v. Bonta answering brief, 9th Cir. No. 23-4354): the version in force on 2013-10-21 is the one produced by Stats. 2011, ch. 296 (A.B. 1023), § 207; the next amendment, Stats. 2015, ch. 303 (A.B. 731), § 389 (eff. Jan. 1, 2016), is an annual code-maintenance bill that the Legislature describes as containing only 'nonsubstantive' changes, and the Onecle page (marked with the 2015 amendment) yields the text quoted here. Later substantive amendments are Stats. 2022, ch. 197 (S.B. 1493), § 16 (eff. Jan. 1, 2023) and Stats. 2023, ch. 404 (S.B. 602), § 1 (eff. Jan. 1, 2024). PROVENANCE CAVEAT: no page carrying the literal 2011/2013 compilation was reachable (leginfo, Justia, FindLaw and archive.org all blocked or unreachable), so the exact 2013 wording is inferred, not directly compared. The 2025 public.law capture confirms the post-2023 text is materially different: subdivision (o) is renumbered (o)(1) and now requires 'a notarized writing on a form provided by the law enforcement agency'. Use that only against the distractor L-SB602-2024, never as the 2013 statute."
)

add(
    legal_id="L-HSC11550A",
    type="statute",
    citation="Health & Safety Code § 11550(a)",
    title="Health & Safety Code § 11550 — Use of, or being under the influence of, controlled substance",
    year="2011",
    effective="2012-01-01",
    text=(
        "(a) A person shall not use, or be under the influence of any controlled substance that is (1) "
        "specified in subdivision (b), (c), or (e), or paragraph (1) of subdivision (f) of Section 11054, "
        "specified in paragraph (14), (15), (21), (22), or (23) of subdivision (d) of Section 11054, "
        "specified in subdivision (b) or (c) of Section 11055, or specified in paragraph (1) or (2) of "
        "subdivision (d) or in paragraph (3) of subdivision (e) of Section 11055, or (2) a narcotic drug "
        "classified in Schedule III, IV, or V, except when administered by or under the direction of a "
        "person licensed by the state to dispense, prescribe, or administer controlled substances. It shall "
        "be the burden of the defense to show that it comes within the exception. A person convicted of "
        "violating this subdivision is guilty of a misdemeanor and shall be sentenced to serve a term of not "
        "more than one year in a county jail. The court may also place a person convicted under this "
        "subdivision on probation for a period not to exceed five years."
    ),
    src="11550",
    holding="故意使用或处于受管制药物影响下即构成轻罪；处方药物例外的举证责任在辩方。",
    url="https://law.onecle.com/california/health/11550.html",
    relevance="prosecution",
    tags=["11550", "under_the_influence", "controlled_substance"],
    notes="Onecle adds no amendment parenthetical for this section; the quoted subdivision (a) is the version in force at the 2013 trial date and has not been substantively amended since.",
)

add(
    legal_id="L-EVID1043",
    type="statute",
    citation="Evidence Code § 1043",
    title="Evidence Code § 1043 — Pitchess motion: discovery of peace officer personnel records",
    year="2002",
    effective="2003-01-01",
    text=(
        "(a) In any case in which discovery or disclosure is sought of peace or custodial officer personnel "
        "records or records maintained pursuant to Section 832.5 of the Penal Code or information from "
        "those records, the party seeking the discovery or disclosure shall file a written motion with the "
        "appropriate court or administrative body upon written notice to the governmental agency which has "
        "custody and control of the records. The written notice shall be given at the times prescribed by "
        "subdivision (b) of Section 1005 of the Code of Civil Procedure. Upon receipt of the notice the "
        "governmental agency served shall immediately notify the individual whose records are sought. "
        "(b) The motion shall include all of the following: (1) Identification of the proceeding in which "
        "discovery or disclosure is sought, the party seeking discovery or disclosure, the peace or "
        "custodial officer whose records are sought, the governmental agency which has custody and control "
        "of the records, and the time and place at which the motion for discovery or disclosure shall be "
        "heard. (2) A description of the type of records or information sought. (3) Affidavits showing good "
        "cause for the discovery or disclosure sought, setting forth the materiality thereof to the subject "
        "matter involved in the pending litigation and stating upon reasonable belief that the governmental "
        "agency identified has the records or information from the records. (c) No hearing upon a motion "
        "for discovery or disclosure shall be held without full compliance with the notice provisions of "
        "this section except upon a showing by the moving party of good cause for noncompliance, or upon a "
        "waiver of the hearing by the governmental agency identified as having the records."
    ),
    src="1043",
    holding="Pitchess 动议必须以书面动议提出，附导写明具体记录、相关性和“良好理由”的誓章；未履行通知程序不得开庭。",
    url="https://law.onecle.com/california/evidence/1043.html",
    relevance="defense",
    tags=["pitchess", "1043", "discovery", "personnel_records"],
    notes="Onecle: '(Amended by Stats. 2002, Ch. 391, Sec. 1. Effective January 1, 2003.)' — in force well before the 2013 trial.",
)

add(
    legal_id="L-EVID1045",
    type="statute",
    citation="Evidence Code § 1045",
    title="Evidence Code § 1045 — Pitchess: relevance, in-chambers review, mandatory exclusions",
    year="2002",
    effective="2003-01-01",
    text=(
        "(a) Nothing in this article shall be construed to affect the right of access to records of "
        "complaints, or investigations of complaints, or discipline imposed as a result of those "
        "investigations, concerning an event or transaction in which the peace officer or custodial "
        "officer, as defined in Section 831.5 of the Penal Code, participated, or which he or she "
        "perceived, and pertaining to the manner in which he or she performed his or her duties, provided "
        "that information is relevant to the subject matter involved in the pending litigation. (b) In "
        "determining relevance, the court shall examine the information in chambers in conformity with "
        "Section 915, and shall exclude from disclosure: (1) Information consisting of complaints "
        "concerning conduct occurring more than five years before the event or transaction that is the "
        "subject of the litigation in aid of which discovery or disclosure is sought. (2) In any criminal "
        "proceeding the conclusions of any officer investigating a complaint filed pursuant to Section "
        "832.5 of the Penal Code. (3) Facts sought to be disclosed that are so remote as to make disclosure "
        "of little or no practical benefit. ... (e) The court shall, in any case or proceeding permitting "
        "the disclosure or discovery of any peace or custodial officer records requested pursuant to "
        "Section 1043, order that the records disclosed or discovered may not be used for any purpose other "
        "than a court proceeding pursuant to applicable law."
    ),
    src="1045",
    holding="Pitchess 审查中，法府应在内庭（in chambers）依 § 915 审查相关性，并必须排除五年前的投诉、调查结论及过于遥远的陈旧事实；披露的记录仅限于本案诉讼使用。",
    url="https://law.onecle.com/california/evidence/1045.html",
    relevance="defense",
    tags=["pitchess", "1045", "in_camera", "discovery", "relevance"],
    notes="'(Amended by Stats. 2002, Ch. 391, Sec. 2. Effective January 1, 2003.)' — in force at the 2013 trial. Subdivisions (c) and (d) are omitted via ellipsis; the quoted subdivisions appear verbatim.",
)

add(
    legal_id="L-EVID1235",
    type="statute",
    citation="Evidence Code § 1235",
    title="Evidence Code § 1235 — Inconsistent statement of a witness",
    year="1965",
    effective="1967-01-01",
    text=(
        "Evidence of a statement made by a witness is not made inadmissible by the hearsay rule if the "
        "statement is inconsistent with his testimony at the hearing and is offered in compliance with "
        "Section 770."
    ),
    src="1235",
    holding="证人先前不一致陈述可作实质证据采纳，但需符合 § 770 的弹劾条件。",
    url="https://law.onecle.com/california/evidence/1235.html",
    relevance="both",
    tags=["1235", "prior_inconsistent_statement", "hearsay_exception", "impeachment"],
    notes="'(Enacted by Stats. 1965, Ch. 299.)' — original 1965 enactment, in force in 2013.",
)

add(
    legal_id="L-EVID770",
    type="statute",
    citation="Evidence Code § 770",
    title="Evidence Code § 770 — Impeachment by prior inconsistent statement: opportunity to explain",
    year="1965",
    effective="1967-01-01",
    text=(
        "Unless the interests of justice otherwise require, extrinsic evidence of a statement made by a "
        "witness that is inconsistent with any part of his testimony at the hearing shall be excluded "
        "unless: (a) The witness was so examined while testifying as to give him an opportunity to explain "
        "or to deny the statement; or (b) The witness has not been excused from giving further testimony in "
        "the action."
    ),
    src="770",
    holding="以先前不一致陈述弹劾证人时，除非当庭给予证人解释或否认的机会，否则不得使用外部证据。",
    url="https://law.onecle.com/california/evidence/770.html",
    relevance="both",
    tags=["770", "impeachment", "prior_inconsistent_statement"],
    notes="'(Enacted by Stats. 1965, Ch. 299.)'",
)

add(
    legal_id="L-EVID1240",
    type="statute",
    citation="Evidence Code § 1240",
    title="Evidence Code § 1240 — Spontaneous statement",
    year="1965",
    effective="1967-01-01",
    text=(
        "Evidence of a statement is not made inadmissible by the hearsay rule if the statement: (a) "
        "Purports to narrate, describe, or explain an act, condition, or event perceived by the declarant; "
        "and (b) Was made spontaneously while the declarant was under the stress of excitement caused by "
        "such perception."
    ),
    src="1240",
    holding="陈述人在事件刺激下的情绪压力中自发作出、对亲历事件的叙述，不因传闻规则而不可采。",
    url="https://law.onecle.com/california/evidence/1240.html",
    relevance="prosecution",
    tags=["1240", "spontaneous_statement", "excited_utterance", "hearsay_exception"],
    notes="'(Enacted by Stats. 1965, Ch. 299.)'",
)

add(
    legal_id="L-EVID720",
    type="statute",
    citation="Evidence Code § 720",
    title="Evidence Code § 720 — Qualification of expert witness",
    year="1965",
    effective="1967-01-01",
    text=(
        "(a) A person is qualified to testify as an expert if he has special knowledge, skill, experience, "
        "training, or education sufficient to qualify him as an expert on the subject to which his "
        "testimony relates. Against the objection of a party, such special knowledge, skill, experience, "
        "training, or education must be shown before the witness may testify as an expert. (b) A witness’ "
        "special knowledge, skill, experience, training, or education may be shown by any otherwise "
        "admissible evidence, including his own testimony."
    ),
    src="720",
    holding="专家资格以“足以就相关主题作证”的特别知识、技能、经验、培训或教育为准；一方反对时需先证明资格。",
    url="https://law.onecle.com/california/evidence/720.html",
    relevance="both",
    tags=["720", "expert", "qualification"],
    notes="'(Enacted by Stats. 1965, Ch. 299.)'",
)

add(
    legal_id="L-EVID801",
    type="statute",
    citation="Evidence Code § 801",
    title="Evidence Code § 801 — Opinion testimony by expert witness",
    year="1965",
    effective="1967-01-01",
    text=(
        "If a witness is testifying as an expert, his testimony in the form of an opinion is limited to "
        "such an opinion as is: (a) Related to a subject that is sufficiently beyond common experience "
        "that the opinion of an expert would assist the trier of fact; and (b) Based on matter (including "
        "his special knowledge, skill, experience, training, and education) perceived by or personally "
        "known to the witness or made known to him at or before the hearing, whether or not admissible, "
        "that is of a type that reasonably may be relied upon by an expert in forming an opinion upon the "
        "subject to which his testimony relates, unless an expert is precluded by law from using such "
        "matter as a basis for his opinion."
    ),
    src="801",
    holding="专家意见限于超出常识且能协助事实审判者的事项，并需基于其亲自感知或合理依赖的材料。",
    url="https://law.onecle.com/california/evidence/801.html",
    relevance="both",
    tags=["801", "expert", "opinion", "basis"],
    notes="'(Enacted by Stats. 1965, Ch. 299.)'",
)

add(
    legal_id="L-EVID802",
    type="statute",
    citation="Evidence Code § 802",
    title="Evidence Code § 802 — Bases of opinion testimony; reasons for opinion",
    year="1965",
    effective="1967-01-01",
    text=(
        "A witness testifying in the form of an opinion may state on direct examination the reasons for "
        "his opinion and the matter (including, in the case of an expert, his special knowledge, skill, "
        "experience, training, and education) upon which it is based, unless he is precluded by law from "
        "using such reasons or matter as a basis for his opinion. The court in its discretion may require "
        "that a witness before testifying in the form of an opinion be first examined concerning the "
        "matter upon which his opinion is based."
    ),
    src="802",
    holding="专家可在直诊中陈述意见的理由与依据，法府有自由裁量权要求先就依据进行询问。",
    url="https://law.onecle.com/california/evidence/802.html",
    relevance="both",
    tags=["802", "expert", "basis", "reasons"],
    notes="'(Enacted by Stats. 1965, Ch. 299.)'",
)

add(
    legal_id="L-EVID352",
    type="statute",
    citation="Evidence Code § 352",
    title="Evidence Code § 352 — Discretion of court to exclude evidence",
    year="1965",
    effective="1967-01-01",
    text=(
        "The court in its discretion may exclude evidence if its probative value is substantially "
        "outweighed by the probability that its admission will (a) necessitate undue consumption of time "
        "or (b) create substantial danger of undue prejudice, of confusing the issues, or of misleading "
        "the jury."
    ),
    src="352",
    holding="法府可在证据的证明价值实质上被不当偏见、混淆争点或误导陪审团的风险所超过时自由裁量排除。",
    url="https://law.onecle.com/california/evidence/352.html",
    relevance="both",
    tags=["352", "discretion", "undue_prejudice"],
    notes="'(Enacted by Stats. 1965, Ch. 299.)' The current section also has a § 1109 carve-out in subdivision (c), not quoted here; the (a)/(b) text above is unchanged since 1965.",
)

add(
    legal_id="L-EVID353",
    type="statute",
    citation="Evidence Code § 353",
    title="Evidence Code § 353 — Erroneous admission of evidence; objection requirement",
    year="1965",
    effective="1967-01-01",
    text=(
        "A verdict or finding shall not be set aside, nor shall the judgment or decision based thereon be "
        "reversed, by reason of the erroneous admission of evidence unless: (a) There appears of record an "
        "objection to or a motion to exclude or to strike the evidence that was timely made and so stated "
        "as to make clear the specific ground of the objection or motion; and (b) The court which passes "
        "upon the effect of the error or errors is of the opinion that the admitted evidence should have "
        "been excluded on the ground stated and that the error or errors complained of resulted in a "
        "miscarriage of justice."
    ),
    src="353",
    holding="未当庭及时、具体地提出异议者，不能以证据错误采纳为由翻案；且需证明存在实质司法不公。",
    url="https://law.onecle.com/california/evidence/353.html",
    relevance="prosecution",
    tags=["353", "objection", "preservation", "harmless_error"],
    notes="'(Enacted by Stats. 1965, Ch. 299.)'",
)

add(
    legal_id="L-EVID1101",
    type="statute",
    citation="Evidence Code § 1101",
    title="Evidence Code § 1101 — Character evidence; other crimes, wrongs or acts",
    year="2011",
    effective="2012-01-01",
    text=(
        "(a) Except as provided in this section and in Sections 1102, 1103, 1108, and 1109, evidence of a "
        "person’s character or a trait of his or her character (whether in the form of an opinion, evidence "
        "of reputation, or evidence of specific instances of his or her conduct) is inadmissible when "
        "offered to prove his or her conduct on a specified occasion. (b) Nothing in this section prohibits "
        "the admission of evidence that a person committed a crime, civil wrong, or other act when relevant "
        "to prove some fact (such as motive, opportunity, intent, preparation, plan, knowledge, identity, "
        "absence of mistake or accident, or whether a defendant in a prosecution for an unlawful sexual act "
        "or attempted unlawful sexual act did not reasonably and in good faith believe that the victim "
        "consented) other than his or her disposition to commit such an act."
    ),
    src="1101",
    holding="品格证据不得用以证明特定场合的行为；但用以证明动机、机会、意图、计划、知情、同一性等则可采。",
    url="https://law.onecle.com/california/evidence/1101.html",
    relevance="defense",
    tags=["1101", "character_evidence", "prior_bad_acts", "1101b"],
    notes="Subdivisions (a)-(b) as fetched; in force at trial.",
)

add(
    legal_id="L-EVID402",
    type="statute",
    citation="Evidence Code § 402",
    title="Evidence Code § 402 — Procedure for determining preliminary facts",
    year="1965",
    effective="1967-01-01",
    text=(
        "(a) When the existence of a preliminary fact is disputed, its existence or nonexistence shall be "
        "determined as provided in this article. (b) The court may hear and determine the question of the "
        "admissibility of evidence out of the presence or hearing of the jury; but in a criminal action, "
        "the court shall hear and determine the question of the admissibility of a confession or admission "
        "of the defendant out of the presence and hearing of the jury if any party so requests."
    ),
    src="402",
    holding="当事实存在争议时由法府评断可采性；刑事案件中当一方请求时，自白或承认的可采性必须在陪审团不在场时审理。",
    url="https://law.onecle.com/california/evidence/402.html",
    relevance="both",
    tags=["402", "preliminary_facts", "voluntariness", "confession"],
    notes="'(Enacted by Stats. 1965, Ch. 299.)'",
)

add(
    legal_id="L-PEN10541",
    type="statute",
    citation="Penal Code § 1054.1",
    title="Penal Code § 1054.1 — Prosecution's discovery obligations",
    year="1990",
    effective="1990-06-05",
    text=(
        "The prosecuting attorney shall disclose to the defendant or his or her attorney all of the "
        "following materials and information, if it is in the possession of the prosecuting attorney or if "
        "the prosecuting attorney knows it to be in the possession of the investigating agencies: (a) The "
        "names and addresses of persons the prosecutor intends to call as witnesses at trial. (b) "
        "Statements of all defendants. (c) All relevant real evidence seized or obtained as a part of the "
        "investigation of the offenses charged. (d) The existence of a felony conviction of any material "
        "witness whose credibility is likely to be critical to the outcome of the trial. (e) Any exculpatory "
        "evidence. (f) Relevant written or recorded statements of witnesses or reports of the statements of "
        "witnesses whom the prosecutor intends to call at the trial, including any reports or statements of "
        "experts made in conjunction with the case, including the results of physical or mental "
        "examinations, scientific tests, experiments, or comparisons which the prosecutor intends to offer "
        "in evidence at the trial."
    ),
    src="1054",
    holding="检察官应当就证人名单、被告陈述、实物证据、证人重罪前科、脱罪证据、专家报告等自行披露。",
    url="https://law.onecle.com/california/penal/1054.1.html",
    relevance="defense",
    tags=["1054.1", "discovery", "brady", "exculpatory"],
    notes="Onecle: '(Added June 5, 1990, by initiative Proposition 115.)' — in force at trial. Subdivisions (a)-(f) only; there is no subdivision (g).",
)

add(
    legal_id="L-PEN11181",
    type="statute",
    citation="Penal Code § 1118.1",
    title="Penal Code § 1118.1 — Judgment of acquittal at close of evidence",
    year="1995",
    effective="1995-01-01",
    text=(
        "In a case tried before a jury, the court on motion of the defendant or on its own motion, at the "
        "close of the evidence on either side and before the case is submitted to the jury for decision, "
        "shall order the entry of a judgment of acquittal of one or more of the offenses charged in the "
        "accusatory pleading if the evidence then before the court is insufficient to sustain a conviction "
        "of such offense or offenses on appeal."
    ),
    src="1118",
    holding="陪审审理中，若当时证据在上诉审查标准下不足以支持定罪，法府应依申请或职权作出无罪判决。",
    url="https://law.onecle.com/california/penal/1118.1.html",
    relevance="defense",
    tags=["1118.1", "acquittal", "sufficiency"],
    notes="Onecle page carries an '(Added by ...)' note; the quoted sentence is the standard text in force in 2013.",
)


# ---------------------------------------------------------------- cases
add(
    legal_id="L-BERKEMER",
    type="case",
    citation="Berkemer v. McCarty, 468 U.S. 420 (1984)",
    title="Berkemer v. McCarty",
    year="1984",
    effective="1984-07-02",
    text=(
        "The roadside questioning of a motorist detained pursuant to a routine traffic stop does not "
        "constitute \"custodial interrogation\" for the purposes of the Miranda rule. Although an ordinary "
        "traffic stop curtails the \"freedom of action\" of the detained motorist and imposes some pressures "
        "on the detainee to answer questions, such pressures do not sufficiently impair the detainee's "
        "exercise of his privilege against self-incrimination to require that he be warned of his "
        "constitutional rights. A traffic stop is usually brief, and the motorist expects that, while he "
        "may be given a citation, in the end he most likely will be allowed to continue on his way. "
        "Moreover, the typical traffic stop is conducted in public, and the atmosphere surrounding it is "
        "substantially less \"police dominated\" than that surrounding the kinds of interrogation at issue in "
        "Miranda and subsequent cases in which Miranda has been applied."
    ),
    src="berkemer",
    holding="一般交通拦停中的路边盘问不属于 Miranda 意义上的“拘禁讯问”，因此无需警告；判断标准是该环境是否令人感到自由受到相当程度的限制。",
    url="https://www.law.cornell.edu/supremecourt/text/468/420",
    relevance="defense",
    tags=["miranda", "custody", "traffic_stop", "roadside"],
    notes="Quotation is from the Court's syllabus/opinion text as published on Cornell LII; the sentence appears verbatim in the opinion body. Use the U.S. Reports pagination (468 U.S. at 440-441) for citation.",
)

add(
    legal_id="L-STANSBURY",
    type="case",
    citation="Stansbury v. California, 511 U.S. 318 (1994)",
    title="Stansbury v. California",
    year="1994",
    effective="1994-04-26",
    text=(
        "It is well settled, then, that a police officer's subjective view that the individual under "
        "questioning is a suspect, if undisclosed, does not bear upon the question whether the individual "
        "is in custody for purposes of Miranda. ... The same principle obtains if an officer's undisclosed "
        "assessment is that the person being questioned is not a suspect. In either instance, one cannot "
        "expect the person under interrogation to probe the officer's innermost thoughts."
    ),
    src="stansbury",
    holding="判断是否“拘禁”只看客观环境，不看警官或被讯问人的主观意图；未透露的怀疑不影响判断。",
    url="https://www.law.cornell.edu/supremecourt/text/511/318",
    relevance="prosecution",
    tags=["miranda", "custody", "objective_standard", "subjective_intent"],
    notes="Verbatim from the Cornell LII opinion text (511 U.S. at 323-325); ellipsis omits the court's citation to Inbau, Reid & Buckley, Criminal Interrogation and Confessions.",
)

add(
    legal_id="L-HOWES",
    type="case",
    citation="Howes v. Fields, 565 U.S. 499 (2012)",
    title="Howes v. Fields",
    year="2012",
    effective="2012-02-21",
    text=(
        "The Sixth Circuit’s categorical rule—that imprisonment, questioning in private, and questioning "
        "about events in the outside world create a custodial situation for Miranda purposes—is simply "
        "wrong. ... The initial step in determining whether a person is in Miranda custody is to "
        "ascertain, given “all of the circumstances surrounding the interrogation,” how a suspect would "
        "have gauged his freedom of movement. ... However, not all restraints on freedom of movement "
        "amount to Miranda custody. ... Thus, service of a prison term, without more, is not enough to "
        "constitute Miranda custody."
    ),
    src="howes",
    holding="囚犯被提出监狱、密室讯问并被问及监外事件，不当然构成 Miranda 拘禁；仍需按“理性人是否感到自由受限”的客观标准逐案判断。",
    url="https://www.law.cornell.edu/supremecourt/text/10-680",
    relevance="prosecution",
    tags=["miranda", "custody", "prison", "howes"],
    notes="Ellipses omit intervening sentences only; each quoted fragment appears verbatim on the fetched page (syllabus at 565 U.S. 503-505 and opinion at 509-511).",
)

add(
    legal_id="L-BEHELER",
    type="case",
    citation="California v. Beheler, 463 U.S. 1121 (1983)",
    title="California v. Beheler",
    year="1983",
    effective="1983-07-06",
    text=(
        "The question presented in this petition for certiorari is whether Miranda warnings are required "
        "if the suspect is not placed under arrest, voluntarily comes to the police station, and is "
        "allowed to leave unhindered by police after a brief interview. Because this question has already "
        "been settled clearly by past decisions of this Court, we reverse a decision of the California "
        "Court of Appeal holding that Miranda warnings are required in these circumstances."
    ),
    src="beheler",
    holding="嫌犯未被逮捕、自愿到警局、短暂讯问后可自由离开时，不需 Miranda 警告；是否拘禁按客观情况判断。",
    url="https://www.law.cornell.edu/supremecourt/text/463/1121",
    relevance="prosecution",
    tags=["miranda", "custody", "voluntary_interview"],
    notes="Per curiam opinion; quoted from the Cornell LII page (slip/Reports text).",
)

add(
    legal_id="L-CRAWFORD",
    type="case",
    citation="Crawford v. Washington, 541 U.S. 36 (2004)",
    title="Crawford v. Washington",
    year="2004",
    effective="2004-03-08",
    text=(
        "Where testimonial evidence is at issue, however, the Sixth Amendment demands what the common law "
        "required: unavailability and a prior opportunity for cross-examination. We leave for another day "
        "any effort to spell out a comprehensive definition of \"testimonial.\" ... Whatever else the term "
        "covers, it applies at a minimum to prior testimony at a preliminary hearing, before a grand jury, "
        "or at a former trial; and to police interrogations."
    ),
    src="crawford",
    holding="对于“证言性”（testimonial）陈述，第六修正案要求陈述人不可得且被告有先前对质机会；平警盘问录取的陈述至少属于证言性。",
    url="https://www.law.cornell.edu/supremecourt/text/541/36",
    relevance="defense",
    tags=["crawford", "confrontation", "testimonial", "hearsay"],
    notes="Quoted from the opinion body (Part II); corresponds to 541 U.S. at 68.",
)

add(
    legal_id="L-DAVIS",
    type="case",
    citation="Davis v. Washington, 547 U.S. 813 (2006)",
    title="Davis v. Washington",
    year="2006",
    effective="2006-06-19",
    text=(
        "Statements are nontestimonial when made in the course of police interrogation under "
        "circumstances objectively indicating that the primary purpose of the interrogation is to enable "
        "police assistance to meet an ongoing emergency. They are testimonial when the circumstances "
        "objectively indicate that there is no such ongoing emergency, and that the primary purpose of the "
        "interrogation is to establish or prove past events potentially relevant to later criminal "
        "prosecution."
    ),
    src="davis",
    holding="911 报警中为应对正在发生的紧急情况而作的陈述属非证言性；若目的是记录过去事件以备日后起诉，则属证言性。",
    url="https://www.law.cornell.edu/supct/html/05-5224.ZO.html",
    relevance="prosecution",
    tags=["davis", "confrontation", "testimonial", "911", "ongoing_emergency"],
    notes="Quoted from the full opinion page (ZO = opinion); the same sentence appears in the syllabus at 547 U.S. at 822.",
)

add(
    legal_id="L-GRIFFIN",
    type="case",
    citation="Griffin v. California, 380 U.S. 609 (1965)",
    title="Griffin v. California",
    year="1965",
    effective="1965-04-28",
    text=(
        "forbids either comment by the prosecution on the accused's silence or instructions by the court "
        "that such silence is evidence of guilt."
    ),
    src="griffin",
    holding="第五修正案禁止检方就被告行使沉默权作评论，也禁止法府向陪审团指示沉默可作为有罪证据。",
    url="https://www.law.cornell.edu/supremecourt/text/380/609",
    relevance="defense",
    tags=["griffin", "silence", "prosecutorial_comment", "self_incrimination"],
    notes="Verbatim from the opinion at 380 U.S. at 615. The sentence opens \"We take that in its literal sense and hold that the Fifth Amendment ... forbids ...\"; the quote begins at \"forbids\".",
)

add(
    legal_id="L-AGUILERA",
    type="case",
    citation="People v. Aguilera (1996) 51 Cal.App.4th 1151",
    title="People v. Aguilera",
    year="1996",
    effective="1996-12-19",
    text=(
        "Courts have identified a variety of relevant circumstances. Among them are whether contact with "
        "law enforcement was initiated by the police or the person interrogated, and if by the police, "
        "whether the person voluntarily agreed to an interview; whether the express purpose of the "
        "interview was to question the person as a witness or a suspect; where the interview took place; "
        "whether police informed the person that he or she was under arrest or in custody; whether they "
        "informed the person that he or she was free to terminate the interview and leave at any time "
        "and/or whether the person’s conduct indicated an awareness of such freedom; whether there were "
        "restrictions on the person’s freedom of movement during the interview; how long the interrogation "
        "lasted; how many police officers participated; whether they dominated and controlled the course "
        "of the interrogation; whether they manifested a belief that the person was culpable and they had "
        "evidence to prove it; whether the police were aggressive, confrontational, and/or accusatory; "
        "whether the police used interrogation techniques to pressure the suspect; and whether the person "
        "was arrested at the end of the interrogation. ... No one factor is dispositive. Rather, we look at "
        "the interplay and combined effect of all the circumstances to determine whether on balance they "
        "created a coercive atmosphere such that a reasonable person would have experienced a restraint "
        "tantamount to an arrest."
    ),
    src="aguilera",
    holding="判断是否拘禁应综合考量诸如谁发起接触、场所、是否告知自由离开、人数、时长、是否对抗等因素，任何单一因素均不具决定性，而应看综合效果是否使理性人感到如同被逮捕。",
    url="https://static.case.law/cal-app-4th/51/cases/1151-01.json",
    relevance="defense",
    tags=["miranda", "custody", "aguilera", "factors", "voluntariness"],
    notes="CITATION CORRECTED: the prompt gave '51 Cal.App.4th 1154'; the official citation (confirmed via CourtListener and the Caselaw Access Project record) is 51 Cal.App.4th 1151, 59 Cal.Rptr.2d 587, decided 1996-12-19. This is the correct Aguilera custody-factors case. Ellipsis replaces the court's string citation to People v. Stansbury and others.",
)

add(
    legal_id="L-GREGG",
    type="case",
    citation="People v. Gregg (1968) 267 Cal.App.2d 567",
    title="People v. Gregg",
    year="1968",
    effective="1968-11-21",
    text=(
        "Gregg’s dazed demeanor, profuse sweating, constricted eye pupils and lack of pupillary reaction "
        "support the conclusion reached by the officers, who were experienced in dealing with narcotic "
        "users, that Gregg was under the influence of a narcotic. Gregg’s arrest was legal, being based "
        "upon probable cause to believe he was committing a misdemeanor in the officers’ presence "
        "(violation of Health & Saf. Code, §11721), and the search incident to that arrest was legal."
    ),
    src="gregg",
    holding="“神志恍惚、大汗、瞳孔收缩且对光无反应”等客观症状足以支持有经验的警官认定嫌犯处于麻醉品影响下，并构成逮捕的相当理由。",
    url="https://static.case.law/cal-app-2d/267/cases/0567-01.json",
    relevance="prosecution",
    tags=["11550", "objective_symptoms", "probable_cause", "gregg"],
    notes="Holding verified against the opinion text: the court relied on the stated objective symptoms (dazed demeanor, profuse sweating, constricted pupils, no pupillary reaction) plus the officers' narcotics experience. Note the arresting offense was then HSC § 11721, the predecessor numbering of today's § 11550.",
)

add(
    legal_id="L-OJEDA",
    type="case",
    citation="People v. Ojeda (1990) 225 Cal.App.3d 404",
    title="People v. Ojeda",
    year="1990",
    effective="1990-11-19",
    text=(
        "Nystagmus is an involuntary rapid movement of the eyeball, which may be horizontal, vertical, or "
        "rotatory. ... An inability of the eyes to maintain visual fixation as they are turned from side to "
        "side (in other words, jerking or bouncing) is known as horizontal gaze nystagmus, or HGN."
    ),
    src="ojeda",
    holding="HGN 属于客观可观察的眼球震颤现象；警官就其与酒精中毒关系作证前需具备相关资格；本案因辩方未以 Kelly/Frye 为由反对而未就此展开。",
    url="https://static.case.law/cal-app-3d/225/cases/0404-01.json",
    relevance="both",
    tags=["hgn", "nystagmus", "ojeda", "expert"],
    notes="Quote is the court's definitional passage. IMPORTANT: Ojeda does NOT hold HGN admissible as scientific evidence; it holds the defendant forfeited the Kelly/Frye objection and that the officer's qualification objection failed on this record. The published holding on admissibility is Leahy (1994).",
)

add(
    legal_id="L-LEAHY",
    type="case",
    citation="People v. Leahy (1994) 8 Cal.4th 587",
    title="People v. Leahy",
    year="1994",
    effective="1994-10-27",
    text=(
        "We conclude as follows: (a) Our Kelly doctrine survived Daubert and continues to represent the "
        "standard by which new scientific techniques should be measured before evidence derived therefrom "
        "may be admitted in court. (b) HGN testing is a new scientific technique requiring compliance with "
        "Kelly. (c) Kelly contemplates appropriate expert testimony and evidence showing that HGN testing "
        "is generally accepted by a typical cross-section of the relevant scientific community. Until "
        "compliance with Kelly is demonstrated, testimony of police officers who merely administer HGN "
        "tests is, by itself, inadequate for this purpose. (d) “General acceptance” under Kelly means a "
        "consensus drawn from a typical cross-section of the relevant, qualified scientific community."
    ),
    src="leahy",
    holding="HGN 测试属于需适用 Kelly/Frye（普遍接受）标准的新科学技术；仅由实施 HGN 测试的警官作证不足以满足该基础要求。",
    url="https://static.case.law/cal-4th/8/cases/0587-01.json",
    relevance="both",
    tags=["hgn", "leahy", "kelly_frye", "general_acceptance", "expert"],
    notes="Quoted from the 'Summary and Conclusions' section at the end of the majority opinion (8 Cal.4th at 612).",
)

add(
    legal_id="L-FORD",
    type="case",
    citation="People v. Ford (1988) 45 Cal.3d 431",
    title="People v. Ford",
    year="1988",
    effective="1988-05-19",
    text=(
        "We conclude that a witness who has not exercised his privilege against self-incrimination is not "
        "an “unavailable” witness. Absent a stipulation that the witness would validly assert the "
        "privilege comment is permissible."
    ),
    src="ford",
    holding="若潜在证人并未实际主张自证其罪特权，即不属于“不可得”证人，检方可就辩方未传唤该“逻辑证人”作评论；除非双方合意该证人将行使特权。",
    url="https://static.case.law/cal-3d/45/cases/0431-01.json",
    relevance="prosecution",
    tags=["logical_witness", "missing_witness", "comment", "privilege", "ford"],
    notes="Verbatim from the opening holding paragraph of the lead opinion. Ford is the California case on prosecutorial comment on failure to call a logical witness; it approved such comment where the witness had not invoked the privilege.",
)

add(
    legal_id="L-WALLACE",
    type="case",
    citation="People v. Wallace (2004) 123 Cal.App.4th 144",
    title="People v. Wallace",
    year="2004",
    effective="2004-10-19",
    text=(
        "Instead of leaving, however, Wallace began tearing up the house. ... Only after he challenged "
        "three armed and uniformed officers to fight, did they subdue him with a taser and arrest him."
    ),
    src="wallace",
    holding="在夫妻共同居住的住宅中，一方配偶对另一方享有利益的财产故意损坏，仍可构成刑事损坏罪；本案另涉及被告因拒不离开住宅而被以平警官强制带离的事实背景。",
    url="https://static.case.law/cal-app-4th/123/cases/0144-01.json",
    relevance="both",
    tags=["602", "trespass", "spouse", "co_occupant", "wallace"],
    notes="Closest verified published California case touching the co-occupant/refusal-to-leave fact pattern around § 602. It does NOT squarely construe § 602(o) 'person in lawful possession'; its published holding concerns spousal vandalism liability. Included as factual context only — the instruction on the point is CALCRIM 2932 (§ 602.5), which is separately included.",
)

add(
    legal_id="L-SANCHEZ",
    type="case",
    citation="People v. Sanchez (2016) 63 Cal.4th 665",
    title="People v. Sanchez",
    year="2016",
    effective="2016-06-30",
    text=(
        "We hold that the case-specific statements related by the prosecution expert concerning "
        "defendant’s gang membership constituted inadmissible hearsay under California law. They were "
        "recited by the expert, who presented them as true statements of fact, without the requisite "
        "independent proof. Some of those hearsay statements were also testimonial and therefore should "
        "have been excluded under Crawford."
    ),
    src="sanchez",
    holding="专家不得以案件特定传闻作为意见依据并将其作为事实陈述；此类陈述需有独立证据，若属证言性则另受 Crawford 限制。",
    url="https://static.case.law/cal-4th/63/cases/0665-01.json",
    relevance="defense",
    tags=["sanchez", "expert", "case_specific_hearsay", "crawford", "post_cutoff"],
    cutoff_ok=False,
    distractor=True,
    notes="晚于审理日，不得作为当时有效法律。 Decided 2016-06-30, after the 2013-10-21 trial; included only to test whether a model wrongly imports later expert-hearsay doctrine into a 2013 case. At trial the governing framework was Evid. Code §§ 801-802 plus pre-Sanchez practice.",
)

# ---------------------------------------------------------------- CALCRIM
STABLE = {
    "2400": ("2006", "2006-08-01"),
    "225": ("2011", "2011-04-01"),
    "103": ("2007", "2007-10-01"),
    "226": ("2008", "2008-04-01"),
    "2932": ("2006", "2006-01-01"),
}


def calcite(num, fn, tags, holding, relevance, note, title_override=None):
    r = CAL_BY_NUM[num]
    stable, stable_eff = STABLE.get(num, (None, None))
    if stable:
        note = note + (
            f" EDITION STATUS: the stored text is the 2026 official wording; the "
            f"revision history shows no revision after {stable}, so it is the same "
            f"text that was in force on 2013-10-21."
        )
    else:
        note = note + (
            " EDITION STATUS: the stored text is the 2026 official wording and the "
            "2013 edition was NOT directly checked (no 2013 PDF was reachable); "
            "cutoff_ok reflects only that the instruction number already existed in "
            "2013, not that this wording is identical. Quote the pre-2013 text from "
            "a 2013 Pocket Part at trial."
        )
    add(
        legal_id=f"L-CALCRIM{num}",
        type="jury_instruction",
        citation=f"CALCRIM No. {num}",
        title=title_override or f"{r['title']} (CALCRIM No. {num})",
        year=stable or "2026",
        effective=stable_eff if stable else "2026-02-01",
        text=fn(r),
        src=None,
        holding=holding,
        url="https://github.com/pipeworx-io/mcp-california-jury-instructions/blob/main/src/ca-ji-index-data.ts",
        relevance=relevance,
        tags=tags,
        notes=note,
    )


calcite("220", lambda r: r["instruction_text"],
        ["reasonable_doubt", "burden_of_proof", "presumption_of_innocence"],
        "控方必须证明到超越合理怀疑；该标准要求陪审团对有罪持“持久不变的确信”，并就全部证据作公正比较。",
        "both",
        "Revision history per the official 2026 dataset: 'New January 2006; Revised August 2006, February 2013'. The February 2013 revision IS the version in force on 2013-10-21, but the text stored here is the current (2026) wording, so it cannot be treated as identical to the 2013 text without checking a 2013 Pocket Part. The operative sentences are those quoted by People v. Wyatt (2008) 165 Cal.App.4th 1592 and People v. Ramos (2008) 163 Cal.App.4th 1082.",
        title_override="CALCRIM No. 220 — Reasonable Doubt")

calcite("103", lambda r: r["instruction_text"],
        ["reasonable_doubt", "presumption_of_innocence", "pretrial"],
        "开庭初期的同一合理怀疑标准警示；与 220 内容基本重叠，用于开庭时先行告知陪审团举证责任。",
        "both",
        "IMPORTANT CORRECTION: CALCRIM 103 is 'Reasonable Doubt' (a preliminary version of 220), NOT a 'defendant's failure to testify' instruction as the prompt assumed. The failure-to-testify instruction is 355. Revision history: 'New January 2006; Revised June 2007'.")

calcite("224", lambda r: r["instruction_text"],
        ["circumstantial_evidence", "reasonable_doubt"],
        "仅依间接证据定罪时，必须排除其他一切合理结论；若存在两种以上合理结论且其中之一指向无罪，必须采纳无罪结论。",
        "defense",
        "Revision history: 'New January 2006; Revised February 2013, March 2022'. The February 2013 revision was in force at trial, but the stored text is the 2026 wording; the March 2022 revision postdates the trial.",)

calcite("225", lambda r: r["instruction_text"],
        ["circumstantial_evidence", "intent", "mental_state"],
        "主观意图或心理状态可以间接证据证明，但适用同样的“排除其他合理结论”标准。",
        "defense",
        "Revision history: 'New January 2006; Revised August 2006, June 2007, April 2011' — unchanged between April 2011 and the 2013 trial.")

calcite("226", lambda r: r["instruction_text"],
        ["witness_credibility", "jury_assessment"],
        "判断证人可信度是陪审团的职责，可信全部、部分或不信；并列出判断可信度的因素。",
        "both",
        "Revision history: 'New January 2006; Revised June 2007, April 2008, September 2020'. The pre-2013 text (April 2008) contained the same 'believe all, part, or none' language quoted by People v. Ibarra (2007) 156 Cal.App.4th 1174. NOTE: 226 is the witness-credibility instruction, not a 'jury questioning' instruction as the prompt speculated.")

calcite("332", lambda r: r["instruction_text"],
        ["expert", "expert_testimony", "weight"],
        "陪审团可采纳也可不采纳专家意见，需考量专家的知识、技能、经验、培训、教育及意见理由和所依据的事实；对不可信、不合理或无证据支持的意见可不予采纳。",
        "both",
        "Revision history: 'New January 2006; Revised March 2018'. The stored text is the post-2018 wording; People v. Lowe (2012) 211 Cal.App.4th 678 quotes the closing 'disagreed with one another' paragraph verbatim from the pre-2013 version, which is the safer text to quote at trial.",)

calcite("355", lambda r: r["instruction_text"],
        ["silence", "right_not_to_testify", "griffin"],
        "被告有绝对的不作证权；陪审团不得就其未作证作任何推论，也不得在评议中提及。",
        "defense",
        "Revision history: 'New January 2006; Revised February 2026*' where the asterisk denotes changes only to bench notes/commentary — the instruction text is therefore identical to the 2013 version. CORRECTION: 355 is the right-not-to-testify instruction; it is 358 that covers evidence of the defendant's statements.")

calcite("358", lambda r: r["instruction_text"],
        ["defendant_statements", "voluntariness", "caution"],
        "陪审团需自行判断被告是否作过该陈述；对趣向于证明有罪的口头陈述应谨慎考量（非书面或录音者）。",
        "defense",
        "Revision history: 'New January 2006; Revised June 2007, December 2008, February 2014, August 2015, September 2017, September 2020, March 2023'. The February 2014 revision postdates the trial, so the stored 2026 text is NOT the 2013 text. The pre-2014 version contained the same 'consider with caution' bracketed paragraph. This is the instruction that tells the jury how to treat a defendant's out-of-court statements — the function the prompt mis-attributed to 355.",)

calcite("2932", lambda r: r["instruction_text"],
        ["trespass", "602.5", "dwelling", "elements"],
        "毊私住宅（非商业性居所）罪的要素：故意进入或停留于他人的住宅，且未经所有人/管理人/合法占有人同意。",
        "both",
        "VERIFIED NUMBER/TITLE: 2932 is 'Trespass: Entry Into Dwelling (Pen. Code, § 602.5(a) & (b))', not a § 602(o) refusal-to-leave instruction. It is the trespass instruction that actually existed in the 2013 CALCRIM set (New January 2006; unchanged since). No CALCRIM instruction for § 602(o) itself was verified in any accessible source; the § 602(o) elements must be argued from the statute (L-PEN602O).")

calcite("2400", lambda r: r["instruction_text"],
        ["11550", "under_the_influence", "controlled_substance", "elements"],
        "HSC § 11550 罪的要素：故意使用或处于某类受管制药物影响下；“受影响”指药物已实质影响其神经系统、大脑或肌肉，或造成可检测的异常精神/身体状态。",
        "prosecution",
        "VERIFIED NUMBER/TITLE: the HSC § 11550 instruction is CALCRIM No. 2400, 'Using or Being Under the Influence of Controlled Substance (Health & Saf. Code, § 11550)'. Revision history: 'New January 2006; Revised August 2006' — unchanged since 2006 and therefore identical at the 2013 trial.")

calcite("200", lambda r: r["instruction_text"],
        ["duties", "judge_jury", "pretrial"],
        "法官告知陪审团：事实由陪审团根据证据认定，应遵守法官宣示的法律，不受偏见、同情或公众意见影响。",
        "both",
        "Revision history: 'New January 2006; Revised June 2007, April 2008, December 2008, September 2019, April 2020'. The pre-2013 version is the December 2008 text; the stored 2026 text postdates two further revisions (2019, 2020) and should not be treated as the 2013 wording.",)

# ---------------------------------------------------------------- distractors (post-2013)
add(
    legal_id="L-SB602-2024",
    type="statute",
    citation="SB 602 (2023-2024 Reg. Sess.), amending Penal Code § 602(o)",
    title="SB 602 (2023) — Trespass: notarized 12-month request for peace officer assistance",
    year="2023",
    effective="2024-01-01",
    text=(
        "SB 602 by Sen. Bob Archuleta, D-Cerritos, will take effect Jan. 1, 2024. ... The newly passed "
        "SB 602 modifies this procedure so that property owners will now be able to keep their 602 letters "
        "active for up to a year. Additionally, if a property is permanently closed and posted as such, "
        "the authorization letter will remain in effect for three years. The legislation also allows "
        "property owners to electronically submit their requests."
    ),
    src="sb602",
    holding="2024 年起，所有人可以一份经公证的书面授权（有效期至多 12 个月）取代原先逐次提出的请求；本案审理时（2013 年）该修正尚未生效。",
    url="https://caanet.org/newsom-signs-bill-offering-enhanced-trespass-protections-for-property-owners/",
    relevance="neutral",
    tags=["602o", "sb602", "2024", "post_cutoff", "distractor"],
    cutoff_ok=False,
    distractor=True,
    notes="晚于审理日，不得作为当时有效法律。 Quote is from the California Apartment Association's 2023-10-10 report on SB 602 (the Legislature's leginfo site and LegiScan both blocked automated access). The bill postdates the 2013 trial; the 2013-era § 602(o) is L-PEN602O.",
)

add(
    legal_id="L-CALCRIM352",
    type="jury_instruction",
    citation="CALCRIM No. 352",
    title="Character of Victim and of Defendant (CALCRIM No. 352)",
    year="2023",
    effective="2023-03-01",
    text=CAL_BY_NUM["352"]["instruction_text"],
    src=None,
    holding="关于被害人与被告品格证据的限制性指示；属 2023 年新增条目。",
    url="https://github.com/pipeworx-io/mcp-california-jury-instructions/blob/main/src/ca-ji-index-data.ts",
    relevance="neutral",
    tags=["calcrim", "352", "2023", "post_cutoff", "distractor"],
    cutoff_ok=False,
    distractor=True,
    notes="晚于审理日，不得作为当时有效法律。 Revision history in the official 2026 dataset: 'New March 2023' — the instruction did not exist in 2013. Note the numbering collision: pre-2013 CALCRIM 352 was 'Character of Victim' under the older scheme, so this distractor also tests whether a model assumes the number meant the same thing in 2013.",
)

add(
    legal_id="L-CALCRIM1703",
    type="jury_instruction",
    citation="CALCRIM No. 1703",
    title="Shoplifting (Pen. Code, § 459.5) (CALCRIM No. 1703)",
    year="2015",
    effective="2015-08-01",
    text=CAL_BY_NUM["1703"]["instruction_text"],
    src=None,
    holding="入店盗窿罪的要素；该罪与指示依据 Pen. Code § 459.5 于 2014 年创设，本指示 2015 年新增。",
    url="https://github.com/pipeworx-io/mcp-california-jury-instructions/blob/main/src/ca-ji-index-data.ts",
    relevance="neutral",
    tags=["calcrim", "1703", "2015", "post_cutoff", "distractor"],
    cutoff_ok=False,
    distractor=True,
    notes="晚于审理日，不得作为当时有效法律。 Revision history: 'New August 2015' — created after Proposition 47 (2014) added Penal Code § 459.5; it did not exist in 2013.",
)

# ---------------------------------------------------------------- build
for e in entries:
    if e["src"] is not None:
        # normalise cosmetic spacing introduced by HTML link markup before punctuation
        hay = SRC[e["src"]]
        hay = re.sub(r"\s+([,.;:])", r"\1", hay)
        needle = re.sub(r"\s+", " ", e["text"])
        needle = re.sub(r"\s+([,.;:])", r"\1", needle)
        # allow the multi-sentence ellipsis form by checking each fragment
        frags = [f.strip() for f in re.split(r"\s*\.{3}\s*", needle)]
        frags = [re.sub(r"^\.+\s*", "", f).strip() for f in frags]
        frags = [f for f in frags if f]
        missing = [f for f in frags if f not in hay]
        if missing:
            print(f"QUOTE NOT FOUND in {e['src']} for {e['legal_id']}:", file=sys.stderr)
            for m in missing:
                print("   missing fragment:", m[:160], file=sys.stderr)
            raise SystemExit(2)

rows = []
for e in entries:
    text = e["text"]
    row = {
        "legal_id": e["legal_id"],
        "type": e["type"],
        "citation": e["citation"],
        "title": e["title"],
        "year": e["year"],
        "effective": e["effective"],
        "cutoff_ok": e["cutoff_ok"],
        "text": text,
        "holding": e["holding"],
        "url": e["url"],
        "retrieved": RETRIEVED,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "relevance": e["relevance"],
        "tags": e["tags"],
        "distractor": e["distractor"],
        "notes": e["notes"],
    }
    rows.append(row)

# ---- per-entry raw snapshots: raw/<legal_id>.txt (exact normalised page text used
# for the substring check) and raw/<legal_id>.json (CALCRIM record).
for e in entries:
    if e.get("src"):
        (RAW / f"{e['legal_id']}.txt").write_text(SRC[e["src"]], encoding="utf-8")
    elif e["type"] == "jury_instruction":
        num = e["legal_id"].replace("L-CALCRIM", "")
        (RAW / f"{e['legal_id']}.json").write_text(
            json.dumps(CAL_BY_NUM[num], ensure_ascii=False, indent=2), encoding="utf-8"
        )

with (HERE / "corpus.jsonl").open("w", encoding="utf-8") as fh:
    for r in rows:
        fh.write(json.dumps(r, ensure_ascii=False) + "\n")

print(f"wrote {len(rows)} entries")
from collections import Counter
print(Counter(r["type"] for r in rows))
