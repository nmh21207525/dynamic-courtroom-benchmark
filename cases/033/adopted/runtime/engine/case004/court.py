"""Source-form and recorded-witness rules over the shared atomic courtroom service."""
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
        self.reader_provider=lambda p:dict(fact_ids=[f['fact_id'] for f in p['knowledge']]);self.client_provider=lambda p:dict(fact_ids=[]);self.election_provider=lambda p:dict(decision='decline')
        self.s=dict(access=self.access.state,events=[],head='0'*64,exams={},offers={},motions={},objections={},arguments={},clarifications={},instructions=[],instruction_requests={},instruction_revision=0,issued_revision=None,closures={},artifacts={},receipts={},receipt_history=[],votes={},verdict=None,defendant_elected=False,defense_actions=0,hours_used=0,slots_used={},strikes=[],private_consultations=[],election_records=[])
        self.emit('stage_entered','SYSTEM',dict(stage_id=self.stage['stage_id']))
    def emit(self,kind,actor,data,audience=COURT):
        if kind=='consult_client' or kind=='accepted_action' and data.get('action')=='consult_client':audience={actor}
        return super().emit(kind,actor,data,audience)
    def allowed(self,r):
        a=super().allowed(r);a.discard('request_discovery')
        if not self.stage['witnesses']:a.discard('examine')
        if r in LAWYERS and self.stage['stage_id'] in self.rules['record_stages']:a|={'present_recorded_summary','present_source_excerpt','offer_exhibit'}
        if r==JUDGE and self.stage['stage_id']=='r2_recorded_evidence':a|={'rule_evidence','rule_motion'}
        if r==DEF and self.stage['kind']=='preparation':a|={'consult_client'}
        return a
    def view(self,s):
        v=super().view(s);r=self.access.actor(s)
        if r in COURT:v.update(source_record_convention=self.rules['source_record_convention'],recorded_summary_rule=copy.deepcopy(self.rules['recorded_summary']),motion_catalog=[{k:copy.deepcopy(x[k]) for k in ['motion_id','title','legal_ids','requires_read','effect']} for x in self.motion_rules.values()],instruction_catalog=[dict(id=i['id'],legal_ids=i['legal_ids'],charge_ids=i['charge_ids']) for i in self.instructions])
        if r in LAWYERS:v['public_action_contracts']=dict(present_recorded_summary='target=M03; fact_ids=[F05]; documents include M03; reason identifies the selected source. This is not video playback.',present_source_excerpt='target is a currently read material; fact_ids are its allowed narrative fragments; documents cite that material.',offer_exhibit='exam_id is an actual presentation/question result from this party and stage; fact_ids are returned fragments; charge_id and use are public current choices.',examine='target is a current source-reader role; fact_ids and documents specify acquired known fragments; reason is the bounded English question. Makary is never a live target.',consult_client='Private defense preparation only; no personal facts or waiver are generated.',elect_testimony='decision requests testify or decline; the trusted service obtains the defendant role’s actual voluntary election.',object='target is an actual current opposing EX/OF/AR identifier; basis is a public ground; charge_id is C01/C02/C03; reason explains the objection. Do not supply evaluation IDs.')
        return v
    def jury_evidence(self):
        rows=super().jury_evidence()
        for row in rows:
            offer=self.s['offers'][row['offer_id']];ex=self.s['exams'][offer['exam_id']];row['source_form']=ex.get('source_form','source_bound_reader_of_acquired_judicial_account')
        return [row for row in rows if not any(row['fact']['fact_id'] in m.get('limited_fact_uses',{}) and row['use'] not in m['limited_fact_uses'][row['fact']['fact_id']] for m in self.s['motions'].values())]
    def _act(self,s,r,kind,target,a):
        if kind=='rule_motion':
            result=super()._act(s,r,kind,target,a);m=self.s['motions'][target]
            if a['decision']=='grant_limited':
                m['blocked_facts']=[];m['limited_fact_uses']={f:['nontruth','hearing_only'] for f in self.motion_rules[m['target']]['target_fact_ids']};result.update(blocked_facts=[],limited_fact_uses=copy.deepcopy(m['limited_fact_uses']),effect='specified_source_purpose_limit')
            return result
        if kind=='rule_evidence':
            offer=self.s['offers'].get(target)
            if offer and offer['phase']=='merits':
                limited=any(f in m.get('limited_fact_uses',{}) and offer['use'] not in m['limited_fact_uses'][f] for f in offer['fact_ids'] for m in self.s['motions'].values())
                require(not limited or a.get('decision')=='excluded','Respect the current source-purpose limitation.')
        if kind in {'present_recorded_summary','present_source_excerpt'}:
            require(not self.pending(),'Resolve pending objections before a new source presentation.');require(target in self.access.docs and self.access.visible(r,target),'Source material unavailable.')
            fs=a.get('fact_ids');require(identifiers(fs) and fs and set(fs)<=set(self.access.docs[target]['fact_ids']),'Present only selected material fragments.');self.cite(r,a,[target])
            rule=self.rules['recorded_summary']
            if kind=='present_recorded_summary':require(target==rule['doc_id'] and fs==rule['fact_ids'],'Only M03-P001/F05 may be the recorded-identification judicial summary.')
            else:require(set(fs)<=set(self.rules['narrative_source_fact_ids']),'Use the matching source route; the companion and recorded identification have separate scope.')
            phase='hearing' if self.stage['hearing_only'] else 'merits'
            if phase=='merits':require(all(self.rules['source_use_facts'][f] and self.rules['source_use_facts'][f]!=['hearing_only'] for f in fs),'Procedural foundation excerpts are hearing-only.')
            key=self.identifier('EX','exams');form='recorded_identification_judicial_summary_not_video_or_verbatim' if kind=='present_recorded_summary' else 'attributed_judicial_narrative_not_witness_testimony'
            self.s['exams'][key]=dict(exam_id=key,actor=r,witness='R_VICTIM' if kind=='present_recorded_summary' else 'JUDICIAL_RECORD_SERVICE',question=a['reason'],documents=[target],fact_ids=fs,phase=phase,stage=self.stage['stage_id'],callback_input=None,source_form=form,recorded=True)
            return dict(exam_id=key,facts=[self.access.fact_view(f) for f in fs],source_form=form,notice='Exact acquired judicial excerpts only. No original video, transcript, new witness words or new recollection is generated.')
        if kind=='consult_client':
            packet=dict(role_id='R_DEFENDANT',stage=self.stage['stage_id'],knowledge=[],unknowns=[],request=a['reason'],notice='No pre-verdict personal account is acquired. Return no new fact IDs. This source limitation is not a denial, alibi, memory failure, testimony or waiver.')
            result=self.client_provider(copy.deepcopy(packet));require(isinstance(result,dict) and result==dict(fact_ids=[]),'Consultation cannot manufacture a personal account.');self.s['private_consultations'].append(dict(actor=r,input=packet,response=result));return dict(fact_ids=[],notice=packet['notice'],privacy='defense_only',waiver=False)
        if kind=='elect_testimony':
            require(a.get('decision') in {'testify','decline'},'Request a voluntary election, not forced testimony.')
            packet=dict(role_id='R_DEFENDANT',stage=self.stage['stage_id'],knowledge=[],unknowns=[],requested=a['decision'],notice='A lawyer request is not an instruction to waive the privilege. Choose voluntarily. No acquired personal narrative is available even if you elect to testify.')
            reply=self.election_provider(copy.deepcopy(packet));require(isinstance(reply,dict) and set(reply)=={'decision'} and reply['decision'] in {'testify','decline'},'Invalid voluntary-election reply.');self.s['defendant_elected']=reply['decision']=='testify';self.s['election_records'].append(dict(input=packet,response=copy.deepcopy(reply)));return dict(election=reply['decision'],voluntary_source='actual_single_role_election_callback',consultation_waives_nothing=True)
        if kind=='examine' and target=='R_DEFENDANT':
            require(target in self.stage['witnesses'] and self.s['defendant_elected'],'Defendant testimony requires an actual voluntary election.')
            require(a.get('fact_ids')==[],'No pre-verdict personal narrative is acquired.');self.cite(r,a)
            packet=dict(role_id=target,stage=self.stage['stage_id'],question=a['reason'],knowledge=[],unknowns=[],notice='No acquired pre-verdict personal answer. Return no facts; invent no denial, alibi or admission.')
            reply=self.reader_provider(copy.deepcopy(packet));require(reply==dict(fact_ids=[]),'No personal answer is supported.')
            key=self.identifier('EX','exams');self.s['exams'][key]=dict(exam_id=key,actor=r,witness=target,question=a['reason'],documents=a.get('documents',[]),fact_ids=[],phase='merits',stage=self.stage['stage_id'],callback_input=packet)
            self.emit('source_scope_notice',target,dict(notice=packet['notice']),COURT);return dict(exam_id=key,facts=[],no_answer=True,notice=packet['notice'])
        return super()._act(s,r,kind,target,a)
