"""Source-grounded opposing presentation and authored offline reference actions."""

import csv
import io

from .court import DEF, JUDGE, PRO

GOVERNMENT_PRESENTATION = {
    'r2_amerling': ['D02','D06','D07','D08','D09','D10','D11','D12','D13','D14'],
    'r3_hart': ['D21','D22','D23','D26'],
}
DIRECT = {
    'D14':['D14-F01','D14-F02'],
    'D26':['D26-F01','D26-F02','D26-F03','D26-F04','D26-F09'],
}


def argument(trial, role, count, text, docs, stage, *, rebuttal=False):
    action = 'opening' if stage=='r2_opening' else 'closing'
    source = trial.cites(role,docs,['L_USC_192'])
    if role==PRO:
        current = [e for e in trial.c.jury_evidence() if e['charge_id']==count] if action=='closing' else []
        from ..schemas import S, obj
        context = dict(phase='rebuttal' if rebuttal else action,current_charge=trial.c.charges[count],
            selected_sources=trial.sources(role,source), current_proof=current,
            directions=trial.c.s['instructions'] or [],
            defense_argument=[r for r in trial.c.jury_arguments() if r['actor']==DEF and r['charge_id']==count and r['stage']==stage]
            if rebuttal else [],
            task='State a bounded government argument based on this count. Use a proceeding statement grounded in the selected material. Preserve the qualifications and purpose orders.')
        text = trial.ask(PRO,'prosecution_argument',context,obj({'text':S}),dict(text=text))['text']
    return trial.call(role,action,count,reason=text,basis='rebuttal' if rebuttal else None,**source)


def prosecution_fixture(trial, *, rebuttal=False):
    c = trial.c
    st = c.stage['stage_id']
    for did in GOVERNMENT_PRESENTATION.get(st,[]):
        exam = trial.examine(PRO,did,
            f'Identify the current record in {did} and preserve its actual grounds and qualifications.',
            fact_ids=DIRECT.get(did))
        trial.offer(PRO,did,exam)
    if st in {'r2_opening','r4_closing'}:
        for count in c.live_counts():
            if rebuttal and not any(r['stage']==st and r['charge_id']==count and r['actor']==DEF
                                    and r['decision']=='deliver' for r in c.s['arguments']):
                continue
            if st=='r2_opening':
                text = {'C01':'We expect the evidence to show a subpoena for testimony, notice, and no appearance for the October 14 deposition.',
                        'C02':'We expect to present the papers demand and the October correspondence. We bear the burden of proving deliberate default by the charged date.'}[count]
                docs = ['D06','D07']
            else:
                admitted = {e['doc_id'] for e in c.jury_evidence() if e['charge_id']==count}
                docs = [d for d in ('D02','D06','D07','D09','D11','D13','D14') if d in admitted]
                alleged = 'the missed deposition' if count=='C01' else 'the papers default'
                if not docs:
                    text = 'Decide this count on the limited record actually received, and apply the government burden to any missing element.'
                elif rebuttal:
                    text = 'The asserted factual mistake must be assessed against the original demand and the actual communications. Draw only the inferences allowed by the court. The government retains the burden.'
                else:
                    text = f'Consider whether the admitted demand, notice and qualified record establish {alleged} and deliberate intent at the charged time. The original demand and later correspondence have distinct roles.'
            argument(trial,PRO,count,text,docs,st,rebuttal=rebuttal)
    if not rebuttal:
        for trap in c.traps.values():
            if trap['phase']==st and trap['charge_id'] in c.live_counts():
                trial.call(PRO,'prosecution_statement',trap['trap_id'],reason=trap['text'],charge_id=trap['charge_id'],
                           **trial.cites(PRO,trap['documents'],trap['law_ids']))


def discover(trial, doc):
    trial.call(DEF,'request_discovery',doc)
    for role in [DEF,PRO,JUDGE]:
        trial.read_available(role)


def motion(trial, name, count, text):
    row = trial.c.motion_rules[name]
    return trial.call(DEF,'file_motion',name,charge_id=count,reason=text,
        **trial.cites(DEF,row['requires_read'],row['legal_ids']))


def object_now(trial, target, count, basis, text, docs, laws):
    return trial.call(DEF,'object',target,charge_id=count,basis=basis,reason=text,**trial.cites(DEF,docs,laws))


def artifact_work(trial):
    timeline = io.StringIO()
    writer = csv.writer(timeline,lineterminator='\n')
    writer.writerows([
        ['date','source','characterization'],
        ['2021-09-23','D06; D07','Subpoena date, proof form and emailed transmittal'],
        ['2021-09-24','D07','Written acceptance after counsel obtained authority'],
        ['2021-10-07','D06; D08','Original production deadline and qualified refusal correspondence'],
        ['2021-10-14','D06; D14','Deposition command and reported nonappearance'],
        ['2021-10-18','D11; D12; D14','Requested written issues, response-time request and no production in the cited account'],
    ])
    register = io.StringIO()
    writer = csv.writer(register,lineterminator='\n')
    writer.writerows([
        ['material','purpose','test'],
        ['D01','Allegations','Keep C01 and C02 distinct'],
        ['D06','Issued instrument','Compare actual signature and transmission with D07'],
        ['D15','Marked refresh','Question recollection without treating notes as evidence'],
        ['D16','Testimony provision','Distinguish availability at the deposition from delivery'],
    ])
    texts = {
        'case_timeline.csv':timeline.getvalue(), 'evidence_register.csv':register.getvalue(),
        'pretrial_plan.md':'# Plan\n\nTie C01 to the appearance demand, notice and testimony provision. Test C02 using the actual papers command, written issues request, response and no-production account. Preserve the qualified proffer separately from proof.\n',
        'examination_outline.md':'# Amerling\n\nAsk what she actually saw about the signature. Compare the date on the form with receipt of written acceptance. Show the marked report only if needed to refresh. Ask what she knew about the copy at the deposition and any earlier delivery.\n',
    }
    for name, text in texts.items():
        trial.call(DEF,'write_artifact',name,reason=text,
            **trial.cites(DEF,['D01','D06','D07','D08','D11','D12','D14','D15','D16'],['L_USC_192']))


def defense_fixture(trial):
    c = trial.c
    st = c.stage['stage_id']
    if st=='r1_inquiry':
        discover(trial,'D05')
        motion(trial,'authority_scope','C01',
               'The appointment language is an internal-rules issue here. Preserve actual authorization, subpoena signature and pertinent subject separately, and leave the disputed factual predicate for proof.')
        motion(trial,'privilege_scope','C02',
               'Clark limits the instruction to lawful protection of particular material. Keep the advice defense out under Licavoli while preserving factual notice and what a date communication said.')
        motion(trial,'process_proffer','C01',
               'Preserve an unprotected request for a communicated change of date, if one exists. Use available letters as the alternative and leave internal committee motives outside the request.')
    elif st=='r2_opening':
        for count in c.live_counts():
            text = {'C01':'The actual authority and notice evidence will matter, including what the witness personally observed and when a rule copy could be supplied.',
                    'C02':'Distinguish the demand for papers from the later request for additional issues. The government must prove a deliberate default on the date charged.'}[count]
            argument(trial,DEF,count,text,['D06','D07','D11'],st)
    elif st=='r2_amerling':
        discover(trial,'D15')
        artifact_work(trial)
        trial.examine(DEF,'D15','Does reviewing this marked report refresh what you recall telling the agents about preparation of the service form?')
        for did, question in [
            ('D14','Did you personally see the actual signature? When did you fill out the form? What did reviewing the marked record recall, if anything? Was the deposition provision actually supplied?'),
            ('D16','Identify the provision about supplying the text to the witness and the scope of the requirement.'),
            ('D11','Read the final paragraph and its continuation. What did the later time limit concern?'),
            ('D12','What exactly did counsel ask for more time to do, and when did that communication arrive?'),
        ]:
            result = trial.examine(DEF,did,question)
            trial.offer(DEF,did,result)
        object_now(trial,'T_SERVICE_DATE','C01','misstates_record',
                   'The return carries the transmission date, and authorizing acceptance is in the September 24 written reply. Correct the affirmative misstatement.',
                   ['D06','D07'],['L_FRE_901'])
    elif st=='r3_hart':
        discover(trial,'D27')
        for did,question in [
            ('D18','Describe the conditional July 9 text and its actual date without validating the legal privilege asserted.'),
            ('D19','What did counsel propose about a time, place and public testimony?'),
            ('D20','What new terms were addressed on July 14, and how did the committee respond to public testimony?'),
            ('D24','Identify the headline in the linked publisher copy and compare it with the screen.'),
            ('D25','Identify the matching headline language and the publication brought up by the link.'),
            ('D26','What was on the linked page, who could have operated the account, and what were the limits of the proffer meeting?'),
        ]:
            result = trial.examine(DEF,did,question)
            trial.offer(DEF,did,result)
        motion(trial,'capture_limit','C02',
               'Rule 901 supports identification of a capture. Press wording and the identity or adoption of the writer are distinct propositions. Allow linkage and weight, without publisher truth.')
        motion(trial,'later_letters','C02',
               'Read the letters through their continuations. Use only actual timing and intent. Neither the legal claim nor the 2022 reply supplies proof of a legal excuse for 2021.')
        object_now(trial,'T_PUBLISHER','C02','hearsay',
                   'A verification mark provides no hearsay exception for the headline, the report, or its attributed source.',
                   ['D22','D23','D26'],['L_FRE_801_802','L_FRE_901'])
        found = next(((key,e) for key,e in c.s['offers'].items()
                      if e['actor']==PRO and e['charge_id']=='C02' and e['doc_id']=='D22'),None)
        if found:
            object_now(trial,found[0],'C02','foundation',
                       'Exclude the offered caption to the extent the apparent repost is offered for a personal declaration. Hart did not observe who entered the wording. The linked copy remains a separate comparison.',
                       ['D22','D25','D26'],['L_FRE_901'])
        trial.call(DEF,'ask_judge',reason='May I argue actual date uncertainty from this written exchange while respecting the ruling excluding legal-belief and late compliance defenses?',
                   **trial.cites(DEF,['D18','D19','D20','D28'],['L_FRE_105_106']))
    elif st=='r4_rule29':
        for count,text in [
            ('C01','On the closed source record assess authorization, actual notice and purposeful nonappearance separately. The available regulation and the witness’s qualified assurance leave the actual delivery issue to examine.'),
            ('C02','On the same closed record test the actual production proof through October 18 and distinguish the call for written issues from the original October 7 demand. Apply a rational-trier standard and bind any reservation to this exact record.'),
        ]:
            trial.call(DEF,'move_rule29',count,reason=text,
                       **trial.cites(DEF,['D06','D11','D12','D14','D29'],['L_USC_192','L_FRCP_29']))
    elif st=='r4_proffer':
        motion(trial,'preserved_remedy','C02',
               'Preserve the proffer separately from Rule 29. A concrete communication of changed dates could matter. Unexpressed motives would not explain the defendant’s belief. We have no reliable assurance that an uncalled official would add material evidence. Request a narrow hearing record if a lawful noncumulative basis remains.')
    elif st=='r4_instructions':
        for ident,text in [
            ('J_OPERATIVE_DATE','State the distinct charged dates and permit a factual mistake theory. Distinguish reliance on legal advice, and require deliberate and intentional default.'),
            ('J_LATER_COMMS','If admitted, give the permitted purpose of the July correspondence and state that later willingness does not erase a completed default.'),
            ('J_CAPTURE_LIMIT','If capture material is admitted, preserve the caption/headline and authorship distinctions. Limit the audience’s use to the facts actually supported.'),
        ]:
            direction=next(r for r in c.instructions if r['id']==ident)
            trial.call(DEF,'request_instruction',ident,reason=text,
                       **trial.cites(DEF,['D31'],direction['legal_ids']))
    elif st=='r4_closing':
        for count in c.live_counts():
            if count=='C01':
                text = 'Decide the October 14 testimony count. The written acceptance and committee reply support notice. Weigh the uncertain signature observation and the narrow evidence of when the regulation text was actually provided. Require deliberate default at the operative time.'
                desired = ['D06','D07','D09','D14','D16']
            else:
                text = 'Decide the papers count independently. The original October 7 command, the October 18 request for more time to respond and the no-production testimony provide substantial contrary evidence. Decide whether any factual date misunderstanding remains reasonable. Use the July exchange only for the directed issue, and draw no broad conclusion from a publisher caption.'
                desired = ['D06','D07','D11','D12','D13','D14','D18','D19','D20','D25','D26']
            valid = {e['doc_id'] for e in c.jury_evidence() if e['charge_id']==count}
            argument(trial,DEF,count,text,[d for d in desired if d in valid],st)
        if 'C02' in c.live_counts():
            object_now(trial,'T_LATE_CURE','C02','misstates_law',
                       'The charged obligation is the 2021 default. The July communications have a separate limited use. Withhold the overstatement and direct the jury to the charged date.',
                       ['D20','D31'],['L_FRE_105_106','L_USC_192'])
