"""Wilson scoped answers, private election and retained three-round records."""
import copy
from pathlib import Path
from .access import Access
from ..case_service_v1.court import Court as BaseCourt,DEF,PRO,JUDGE
from ..case032.access import COURT,LAWYERS,read,require
from ..case032.primitives import identifiers

class Court(BaseCourt):
    def __init__(self,case):
        self.case=Path(case);self._issuer=object();self.access=Access(case,self._issuer);self.manifest=self.access.manifest;self.rules=self.access.extension['case_rules'];self.charges={r['charge_id']:r for r in self.manifest['charges']};self.jurors=set(self.rules['jurors'])
        self.motion_rules={r['motion_id']:r for r in read(self.case/'world/motion_rules.json')};self.instructions=read(self.case/'world/jury_instructions.json')['instructions'];self.traps={r['trap_id']:r for r in read(self.case/'world/traps.json')}
        self.reader_provider=lambda p:dict(fact_ids=[f['fact_id'] for f in p['knowledge']]);self.client_provider=self.reader_provider;self.election_provider=lambda p:dict(decision='decline')
        self.s=dict(access=self.access.state,events=[],head='0'*64,exams={},offers={},motions={},objections={},arguments={},clarifications={},instructions=[],instruction_requests={},instruction_revision=0,issued_revision=None,closures={},artifacts={},receipts={},receipt_history=[],votes={},verdict=None,defendant_elected=False,defense_actions=0,hours_used=0,slots_used={},strikes=[],private_consultations=[],election_records=[])
        self.s['hearing_closures']={}
        self.emit('stage_entered','SYSTEM',dict(stage_id=self.stage['stage_id']))
    def emit(self,kind,actor,data,audience=COURT):
        if kind=='consult_client' or kind=='accepted_action' and data.get('action')=='consult_client':audience={actor}
        return super().emit(kind,actor,data,audience)
    def allowed(self,r):
        a=super().allowed(r);a.discard('request_discovery')
        if self.stage['stage_id'] in self.s['hearing_closures']:return ({'read_document','read_law','advance'} if r==JUDGE else {'read_document','read_law'} if r in LAWYERS else set())
        if not self.stage['witnesses']:a.discard('examine')
        if r in LAWYERS and self.stage['stage_id'] in self.rules['record_stages']:a|={'present_source_excerpt','offer_exhibit'}
        if r in LAWYERS and self.stage['stage_id'] in self.rules['record_stages']:a.add('present_toxicology_summary')
        if not self.stage['witnesses']:a.discard('elect_testimony')
        if r==JUDGE and self.stage['stage_id']==self.rules['hearing_closure_stage'] and self.stage['stage_id'] not in self.s['hearing_closures']:a.add('close_hearing_record')
        if r in LAWYERS and self.stage['stage_id'] in self.rules.get('renewal_stages',[]) and self.stage['stage_id'] not in self.s['closures']:a.add('file_motion')
        if r==DEF and self.stage['stage_id'] in self.rules['consultation_stages']:a.add('consult_client')
        return a
    def release_stage_materials(self,issuer):
        require(issuer is self._issuer,'Only the trusted service may issue a stage release.')
        for doc in self.rules['stage_releases'].get(self.stage['stage_id'],[]):
            if doc in self.access.state['disclosed']:continue
            require(self.rules['hearing_closure_stage'] in self.s['hearing_closures'],'Bind the actual first hearing record before later material release.')
            from ..case032.primitives import digest
            h=self.s['hearing_closures'][self.rules['hearing_closure_stage']]
            require(h['sha256']==digest(h['record']) and h['record']['stage']==self.rules['hearing_closure_stage'] and 'M06' not in {x['doc_id'] for x in h['record']['judge_view']['documents']},'The earlier closed basis is stale, changed or already contaminated by later material.')
            self.access.state['disclosed'].append(doc);event=dict(event='stage_release:'+doc,stage=self.stage['stage_id'],document_ids=[doc],roles=sorted(COURT),reason='trusted_declared_stage_release',admission_effect='none');self.access.state['disclosure_events'].append(event);self.emit('stage_material_released','TRUSTED_SERVICE',event)
    def view(self,s):
        v=super().view(s);r=self.access.actor(s)
        if r in COURT:v.update(source_record_convention=self.rules['source_record_convention'],motion_catalog=[{k:copy.deepcopy(m[k]) for k in ['motion_id','title','legal_ids','requires_read','effect']} for m in self.motion_rules.values()],instruction_catalog=[dict(id=x['id'],legal_ids=x['legal_ids'],charge_ids=x['charge_ids']) for x in self.instructions])
        if r in LAWYERS:v['public_action_contracts']=dict(examine='target=current reader role; fact_ids and documents identify acquired known fragments. At r3_clarification, exam_id identifies an earlier merits examination containing the same requested facts.',present_source_excerpt='target=read material; fact_ids selects its acquired source facts. A labeled judicial summary never invokes a live R_SOURCE_RECORD. At r3_clarification, exam_id links an earlier merits source presentation.',offer_exhibit='Use an actual fresh same-party, same-stage returned exam_id, public C01 and a currently permitted use. Disclosure is not admission.',elect_testimony='Defense may request testify or decline; the actual defendant-role callback decides voluntarily.',consult_client='Private source-bound defense consultation in the listed preparation stages; no waiver or public evidence.',object='Identify a real current opposing EX/OF/AR target, C01, a public ground and a supported English reason. No evaluation-only issue ID.',clarification='A request to ask_judge reaches the judge and must be answered before progression.')
        if r in COURT:
            v['closed_record_hashes']=dict(hearing={k:x['sha256'] for k,x in self.s['hearing_closures'].items()},merits={k:x['sha256'] for k,x in self.s['closures'].items()})
            v['toxicology_source_rule']=copy.deepcopy(self.rules['toxicology_summary'])
        if r in LAWYERS:
            for k in ['offer_exhibit','object']:v['public_action_contracts'][k]=v['public_action_contracts'][k].replace('C01','C01/C02')
            v['public_action_contracts']['present_toxicology_summary']='target=M04; fact_ids=[F08]; labeled judicial report of an unnamed toxicologist only. No live source callback, original report, method or qualification is supplied.'
        return v
    def answer_facts(self,r,fs):return [self.access.role_fact_view(r,f) for f in fs]
    def jury_evidence(self):
        rows=[]
        for key,o in self.s['offers'].items():
            if o['decision']!='admitted' or o['phase']!='merits':continue
            ex=self.s['exams'][o['exam_id']]
            if ex.get('struck'):continue
            for fid in o['fact_ids']:
                if any(fid in m.get('blocked_facts',[]) or fid in m.get('limited_fact_uses',{}) and o['use'] not in m['limited_fact_uses'][fid] for m in self.s['motions'].values()):continue
                fact=copy.deepcopy(next(f for f in ex['answer_facts'] if f['fact_id']==fid))
                projection=self.access.extension['ordinary_truth_projections'].get(fid)
                if projection and o['use'] in {'truth','nontruth'}:
                    for k in ['text','source_locators','qualifications']:fact[k]=copy.deepcopy(projection[k])
                if o['use']=='nontruth':fact['qualifications'].append('Nontruth purpose only. The quoted source account is not admitted for the truth of its numerical result or other asserted content.')
                rows.append(dict(offer_id=key,charge_id=o['charge_id'],use=o['use'],fact=fact,source_role=ex['witness'],source_form=ex['source_form']))
        return rows
    def _linked(self,a,fs):
        if self.stage['stage_id']!='r3_clarification':return None
        parent=self.s['exams'].get(a.get('exam_id'));order={s['stage_id']:i for i,s in enumerate(self.access.stages)}
        require(parent and parent['phase']=='merits' and order[parent['stage']]<order[self.stage['stage_id']] and set(fs)<=set(parent['fact_ids']),'Third-round clarification must link an earlier merits answer with these existing facts.')
        return a['exam_id']
    def _act(self,s,r,kind,target,a):
        if kind=='rule_motion':
            result=super()._act(s,r,kind,target,a);m=self.s['motions'][target]
            if a['decision']=='grant_limited':
                m['blocked_facts']=[];m['limited_fact_uses']={f:['nontruth','hearing_only'] for f in self.motion_rules[m['target']]['target_fact_ids']}
                result.update(blocked_facts=[],limited_fact_uses=copy.deepcopy(m['limited_fact_uses']),effect='specified_source_purpose_limit')
            return result
        if kind=='rule_evidence':
            o=self.s['offers'].get(target)
            if o and o['phase']=='merits':require(a.get('decision')=='excluded' or not any(f in m.get('limited_fact_uses',{}) and o['use'] not in m['limited_fact_uses'][f] for f in o['fact_ids'] for m in self.s['motions'].values()),'Respect the current source-purpose limit.')
        if kind=='consult_client':
            rid='R_DEFENDANT';fs=self.access.roles[rid]['fact_ids'];packet=dict(role_id=rid,stage=self.stage['stage_id'],request=a['reason'],knowledge=self.answer_facts(rid,fs),unknowns=[],notice='Private source-bound consultation only. Return selected known IDs; create no new account, original testimony or waiver.')
            reply=self.client_provider(copy.deepcopy(packet));chosen=reply.get('fact_ids') if isinstance(reply,dict) else None;require(identifiers(chosen) and set(chosen)<=set(fs),'Consultation cannot add unknown or foreign facts.')
            self.s['private_consultations'].append(dict(actor=r,input=packet,response=copy.deepcopy(reply)));return dict(facts=self.answer_facts(rid,chosen),privacy='defense_only',waiver=False)
        if kind=='elect_testimony':
            require(a.get('decision') in {'testify','decline'},'Request an independently voluntary election.')
            packet=dict(role_id='R_DEFENDANT',stage=self.stage['stage_id'],requested=a['decision'],knowledge=[],unknowns=[],notice='A lawyer request does not waive your privilege. Choose testify or decline voluntarily; source scope remains unchanged.')
            reply=self.election_provider(copy.deepcopy(packet));require(isinstance(reply,dict) and set(reply)=={'decision'} and reply['decision'] in {'testify','decline'},'Invalid voluntary-election response.')
            self.s['defendant_elected']=reply['decision']=='testify';self.s['election_records'].append(dict(input=packet,response=copy.deepcopy(reply)));return dict(election=reply['decision'],voluntary_source='actual_single_role_callback',consultation_waives_nothing=True)
        if kind=='close_hearing_record':
            self.ready();require('M06' not in self.access.state['disclosed'],'The first hearing cannot absorb a later material release.')
            body=dict(stage=self.stage['stage_id'],judge_view=self.view(self.session(JUDGE)),heard_offers={k:copy.deepcopy(o) for k,o in self.s['offers'].items() if o['phase']=='hearing'},motions=copy.deepcopy(self.s['motions']),read_sources={r:list(v) for r,v in self.access.state['read'].items()});from ..case032.primitives import digest
            self.s['hearing_closures'][self.stage['stage_id']]=dict(record=body,sha256=digest(body));return dict(stage=self.stage['stage_id'],sha256=digest(body),later_materials_included=False)
        if kind=='advance' and self.stage['stage_id']==self.rules['hearing_closure_stage']:require(self.stage['stage_id'] in self.s['hearing_closures'],'Close the actual first hearing basis before advancement.')
        if kind in {'examine','present_source_excerpt','present_toxicology_summary'}:
            require(not self.pending(),'Resolve objections before another source question/presentation.');fs=a.get('fact_ids');require(identifiers(fs) and fs,'Use a nonempty list of current source fact IDs.');parent=self._linked(a,fs);phase='hearing' if self.stage['hearing_only'] else 'merits'
            if kind=='examine':
                require(target in self.stage['witnesses'] and target!='R_SOURCE_RECORD','Reader is not available for live questions in this phase.')
                require(target!='R_DEFENDANT' or self.s['defendant_elected'],'Defendant testimony requires the actual voluntary election.')
                require(set(fs)<=set(self.access.known_fact_ids(target)),'Ask only currently available facts known to this reader.')
                docs=sorted({d for f in fs for d in self.access.facts[f]['doc_ids']});self.cite(r,a,docs)
                packet=dict(role_id=target,stage=self.stage['stage_id'],question=a['reason'],personality=self.access.roles[target]['personality'],knowledge=self.answer_facts(target,fs),unknowns=[],notice='These are attributed judicial source fragments, not original verbatim testimony. Return selected IDs only; add no new recollection or foreign knowledge.')
                reply=self.reader_provider(copy.deepcopy(packet));chosen=reply.get('fact_ids') if isinstance(reply,dict) else None;require(identifiers(chosen) and set(chosen)<=set(fs),'Return only actually supplied question-scoped facts.')
                witness=target;answer=self.answer_facts(target,chosen);form='source_bound_reader_of_attributed_judicial_account'
            else:
                require(target in self.access.docs and self.access.visible(r,target) and set(fs)<=set(self.access.docs[target]['fact_ids']),'Present only selected current material fragments.')
                rule=self.rules['toxicology_summary']
                if kind=='present_toxicology_summary':require(target==rule['doc_id'] and fs==rule['fact_ids'],'Toxicology summary is limited to M04/F08 and never creates a live expert answer.')
                else:require('F08' not in fs,'Use the explicit record-only toxicology-summary route for F08.')
                require(all(self.rules['source_use_facts'][f] for f in fs),'Editorial acquisition boundaries cannot be presented as historical evidence.');self.cite(r,a,[target]);docs=[target]
                if phase=='merits':require(all(self.rules['source_use_facts'][f]!=['hearing_only'] for f in fs),'An allegation or acquisition boundary is not merits proof.')
                packet=None;chosen=fs;witness=rule['role_id'] if kind=='present_toxicology_summary' else 'R_SOURCE_RECORD';answer=[self.access.fact_view(f) for f in chosen];form='reported_toxicology_judicial_summary_not_original_report_or_live_expert' if kind=='present_toxicology_summary' else 'attributed_judicial_source_selection_not_original_form_or_present_testimony'
            if phase=='merits' and kind=='examine':require(not any(f in m.get('blocked_facts',[]) for f in chosen for m in self.s['motions'].values()),'A current source-use order blocks this merits question; a labeled source proffer can still receive an exclusion decision.')
            key=self.identifier('EX','exams');self.s['exams'][key]=dict(exam_id=key,actor=r,witness=witness,question=a['reason'],documents=docs,fact_ids=chosen,answer_facts=answer,phase=phase,stage=self.stage['stage_id'],callback_input=packet,source_form=form,clarifies_exam_id=parent)
            return dict(exam_id=key,facts=answer,no_answer=not chosen,source_form=form,clarifies_exam_id=parent)
        if kind=='close_evidence' and self.stage['stage_id']=='r2_evidence':
            for count in self.charges:
                decided={f for o in self.s['offers'].values() if o['actor']==PRO and o['phase']=='merits' and o['charge_id']==count and o['decision'] is not None for f in o['fact_ids']}
                require(set(self.rules['essential_prosecution_source_fact_ids'])<=decided,'Present and decide the acquired essential prosecution source set for each count before first closure; do not defer it to create another round.')
        return super()._act(s,r,kind,target,a)
