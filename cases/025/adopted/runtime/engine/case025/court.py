"""Four-round reported-record court: contracting, pleadings and separate proof."""
import copy
from pathlib import Path
from .access import AccessController,COURT,LAWYERS,read,require
from .primitives import CourtPrimitives,ACCESS,identifiers,digest
from .exchange import ExchangeMixin

INQUIRY={'r1_preliminary_inquiry','r3_prosecution_evidence','r4_defense_and_rebuttal'}
RULING={'r1_close_preliminary_record','r2_pleading_rulings','r3_close_prosecution','r4_final_record'}
CLOSE={'r1_close_preliminary_record','r3_close_prosecution','r4_final_record'}
MERITS_CLOSE=CLOSE-{'r1_close_preliminary_record'}
COUNT_NAMES={'C01':['covered_public_function','official_making','financial_interest','knowing_willful_conduct'],
             'C02':['false_pretense','intent_to_defraud','owner_reliance_transfer','corroboration','charged_value']}
MOTION_WINDOWS={'section_995':{'r1_close_preliminary_record'},'change_victim':{'r2_pleading_motions'},
    'limitations':{'r2_pleading_motions','r4_defense_and_rebuttal'},
    'credibility_scope':{'r3_prosecution_evidence','r4_defense_and_rebuttal'},
    'pattern_eligibility':{'r4_instructions'}}

class BaseCourt(CourtPrimitives,ExchangeMixin):
    def __init__(self,case):
        self.case=Path(case).resolve();self._issuer=object();self.access=AccessController(self.case,self._issuer)
        self.manifest=self.access.manifest;self.rules=self.access.extension['case_rules']
        self.charges={r['charge_id']:r for r in self.manifest['charges']}
        self.motion_rules={r['motion_id']:r for r in read(self.case/'world/motion_rules.json')}
        self.instructions=read(self.case/'world/jury_instructions.json')['instructions']
        self.traps={r['trap_id']:r for r in read(self.case/'world/traps.json')}
        self.jurors={r for r in self.access.roles if r.startswith('R_JUROR_')}
        self.reader_provider=lambda p:dict(fact_ids=[r['fact_id'] for r in p['knowledge']])
        self.s=dict(access=self.access.state,events=[],head=None,defense_actions=0,hours_used=0,slots_used={},
            artifacts={},exams={},offers={},motions={},objections={},emitted_traps=[],arguments=[],closures={},sufficiency={},
            source_orders={},clarifications={},instruction_requests=[],instructions=None,elements_settled=False,
            argument_deliveries={},votes={},verdict=None,owner='Brad_Barth',dispositions={},
            preparation_requests=[],preparation_order=None,preparation_response=None,pattern_order=None,
            allegation_votes={},allegation_dispositions={})
        self.emit('stage_entered','SYSTEM',dict(stage_id=self.stage['stage_id']))
    def rebind(self):self.access.state=self.s['access']
    @property
    def stage(self):return self.access.stage
    def live_counts(self):
        return [c for c in self.charges if c not in self.s['dispositions'] and not any(r['charge_id']==c and r['decision']=='acquit' for r in self.s['sufficiency'].values())]
    def targets(self,role):return self.live_counts() if role in LAWYERS else []
    def active_readers(self):return list(self.stage['witnesses'])
    def allowed(self,role):
        st=self.stage['stage_id'];actions=set()
        if role in COURT:actions|={'read_document','read_law'}
        if role in LAWYERS:
            if self.stage['kind']=='preparation':
                actions|={'request_discovery'}
                if role=='R_DEFENSE':actions|={'interview_client','investigate'}
            if st!='r4_verdict':actions|={'ask_judge'}
            if role=='R_DEFENSE' and st!='r4_verdict':actions|={'write_artifact'}
            if st in INQUIRY:actions|={'examine','offer_exhibit','object','file_motion'}
            if st in {'r1_close_preliminary_record','r2_pleading_motions','r4_instructions'}:actions|={'file_motion'}
            if role=='R_DEFENSE' and st in {'r2_pleading_motions','r2_pleading_rulings'}:actions|={'request_preparation','acknowledge_preparation'}
            if st in MERITS_CLOSE and st in self.s['closures'] and role=='R_DEFENSE':actions|={'move_sufficiency'}
            if st in {'r3_opening','r4_closing'} and self.targets(role):actions|={'opening' if st=='r3_opening' else 'closing','object'}
            if st=='r4_instructions':actions|={'request_instruction'}
        if role=='R_PROSECUTOR' and self.live_counts() and any(t['phase']==st for t in self.traps.values()):actions|={'prosecution_statement'}
        if role=='R_JUDGE':
            if st!='r4_verdict':actions|={'advance','answer_clarification'}
            if st in INQUIRY|RULING|{'r3_opening','r4_instructions','r4_closing'}:actions|={'rule_objection','rule_argument','rule_motion'}
            if st in RULING:actions|={'rule_evidence','limit_exhibit'}
            if st in CLOSE:actions|={'close_evidence'}
            if st in MERITS_CLOSE|{'r4_verdict'}:actions|={'rule_sufficiency'}
            if st=='r4_instructions':actions|={'rule_pattern','settle_elements','issue_instructions'}
            if st=='r4_verdict':actions|={'finalize_verdict'}
        if role in self.jurors:
            if st=='r4_verdict':actions|={'vote'}
            if self.access.state['stage_index']>=7:actions|={'acknowledge_argument'}
        return actions
    def view(self,session):
        role=self.access.actor(session);v=self.access.role_view(session)
        v['allowed_actions']=sorted(self.allowed(role))
        if role in self.jurors:
            return dict(**v,evidence=self.jury_evidence(),arguments=self.jury_arguments(),instructions=copy.deepcopy(self.s['instructions'] or []),
                charge_catalog=copy.deepcopy([self.charges[k] for k in self.live_counts()]),owner=self.s['owner'],
                allegation_catalog=copy.deepcopy(self.rules['allegations']),pattern_order=copy.deepcopy(self.s['pattern_order']),
                notice='Only actual admitted current evidence is proof; arguments and corrections remain separate. The source disposition is withheld.')
        if role in COURT:
            read_ids=set(self.access.state['read'][role])
            v.update(charge_catalog=list(self.charges.values()),allegation_catalog=copy.deepcopy(self.rules['allegations']),owner=self.s['owner'],
                witness_catalog=[dict(role_id=r,display_name=self.access.roles[r]['display_name']) for r in self.active_readers()],
                motion_catalog=[dict(motion_id=k,title=r['title'],legal_ids=r['legal_ids']) for k,r in self.motion_rules.items() if self.stage['stage_id'] in MOTION_WINDOWS.get(k,set())],
                request_catalog=[dict(doc_id=k,title=d['title'],route=d['release']) for k,d in self.access.docs.items() if d['min_round']<=self.access.disclosure_round and set(d['requires_read'])<=read_ids and d['release'] in ({'discovery','client','investigation'} if role=='R_DEFENSE' else {'discovery'})],
                offers=copy.deepcopy(self.s['offers']),motions=copy.deepcopy(self.s['motions']),objections=copy.deepcopy(self.s['objections']),
                arguments=copy.deepcopy(self.s['arguments']),closures=copy.deepcopy(self.s['closures']),sufficiency=copy.deepcopy(self.s['sufficiency']),
                clarifications=copy.deepcopy(self.s['clarifications']),pattern_order=copy.deepcopy(self.s['pattern_order']),
                preparation_order=copy.deepcopy(self.s['preparation_order']),same_event_notice=self.rules['same_event_notice'])
            if self.stage['stage_id']=='r4_instructions':v['instruction_catalog']=copy.deepcopy(self.instructions)
            if role=='R_DEFENSE':v['task']=(self.case/'world/task.md').read_text(encoding='utf8')
        return v
    def unresolved(self):return self.pending() or any(r['answer'] is None for r in self.s['clarifications'].values())
    def _act(self,session,role,k,t,a):
        st=self.stage['stage_id']
        if k in ACCESS:return self.access.dispatch(session,{'action':k,'target':t})
        if k=='write_artifact':
            require(t in self.manifest['required_artifacts'],'Choose a required private product.');self.cite(role,a,private=True)
            self.s['artifacts'][t]=dict(text=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]));return dict(saved=t)
        if k=='advance':
            require(not self.unresolved(),'Resolve actual objections and unanswered clarification requests.')
            require(not any(r['decision'] is None for r in self.s['arguments']),'Review every pending argument version.')
            for entry in self.jury_arguments():require(all(self.received(r,entry) for r in self.jurors),'Deliver the actual argument/correction to each juror.')
            if st in RULING:
                require(all(r['decision'] is not None for r in self.s['offers'].values()) and all(r['decision'] is not None for r in self.s['motions'].values()),'Resolve carried offers/motions in the authorized ruling phase.')
            if st in CLOSE:require(st in self.s['closures'],'Close this separate evidence record.')
            if st in MERITS_CLOSE:require(all(r['decision'] is not None for r in self.s['sufficiency'].values()),'Decide or reserve pending sufficiency requests.')
            if st=='r2_pleading_rulings' and self.s['preparation_order']:
                require(self.s['preparation_response'],'Provide the actually ordered preparation opportunity before advancing.')
            if st=='r4_instructions':require(self.s['elements_settled'] and self.s['instructions'] is not None and self.s['pattern_order'],'Settle count instructions and the separate A01 legal eligibility.')
            nxt=self.access.enter_next_stage(self._issuer);self.emit('stage_entered','SYSTEM',dict(stage_id=nxt));return dict(stage_id=nxt)
        result=self.exchange_action(session,role,k,t,a)
        if result is not NotImplemented:return result
        if k=='offer_exhibit':
            ids=a.get('fact_ids');ex=self.s['exams'].get(a.get('exam_id'));count=a.get('charge_id');use=a.get('use')
            require(t in self.access.docs and ex and ex['actor']==role and ex['stage']==st and identifiers(ids) and ids,'Offer actual returned fragments from this phase.')
            involved={d for f in ids for d in self.access.facts[f]['doc_ids']}
            self.cite(role,a,documents=sorted(involved|{t}))
            require(t in involved and set(ids)<=set(ex['fact_ids']),'The primary material must actually supply offered returned facts.')
            require(count in self.targets(role) and all(self.access.docs[d]['privacy']=='court' and count in self.access.docs[d]['count_scope'] for d in involved),'Use authorized public facts on a live count.')
            require(all(use in self.access.facts[f]['permitted_uses'] for f in ids),'Requested use exceeds source scope.')
            require(st!='r1_preliminary_inquiry' or use=='hearing_only','Preliminary offers enter the preliminary record only.')
            for group in self.rules['question_scope_groups']:
                if set(ids)&set(group):require(set(group)<=set(ids),'Keep the complete cross-material qualification/continuation.')
            key=f'OF{len(self.s["offers"])+1:03}'
            self.s['offers'][key]=dict(offer_id=key,actor=role,doc_id=t,document_ids=sorted(involved),charge_id=count,use=use,fact_ids=self.ordered_groups(ids),exam_id=a['exam_id'],stage=st,
                record='preliminary' if use=='hearing_only' else 'trial',decision=None,reason=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]))
            return self.s['offers'][key]
        if k=='file_motion':return self.file_motion(role,t,a)
        if k=='rule_motion':return self.rule_motion(t,a)
        if k=='request_preparation':
            self.cite(role,a,documents=['D08']);require(t=='C02','Preparation request concerns the proposed owner amendment.')
            row=dict(request_id=f'PR{len(self.s["preparation_requests"])+1:03}',actor=role,reason=a['reason'],stage=st)
            self.s['preparation_requests'].append(row);return row
        if k=='acknowledge_preparation':
            require(self.s['preparation_order'] and t==self.s['preparation_order']['motion_id'],'Respond to the actual ordered opportunity.')
            self.cite(role,a);self.s['preparation_response']=dict(actor=role,order=t,text=a['reason'],stage=st);return self.s['preparation_response']
        if k in {'rule_evidence','limit_exhibit'}:
            r=self.s['offers'].get(t);require(r and st not in self.s['closures'],'Rule before the current evidence closure.')
            require((k=='rule_evidence' and r['decision'] is None) or (k=='limit_exhibit' and r['decision']=='admitted'),'Choose a current eligible offer.')
            self.cite(role,a);decision=a.get('decision');require(decision in {'admitted','excluded'},'Use an admission/exclusion decision.')
            require(a.get('basis') in {None,'reported_record','relevance','hearsay','purpose','source_scope','credibility'},'Local nonacquisition is not an historical foundation concession.')
            require(decision!='admitted' or not any(o['target']==t and o['status']=='sustained' for o in self.s['objections'].values()),'A sustained objection blocks this version.')
            if decision=='admitted' and set(r['document_ids'])&{'D32','D33'}:
                target='CEO_bias' if 'D32' in r['document_ids'] else 'Barth_retaliation'
                require(any(o['target']=='credibility_scope' and o.get('basis')==target and o['decision'] in {'grant','grant_limited'} and o.get('exam_id') in self.s['exams'] for o in self.s['motions'].values()),'Conditional credibility use needs an actual qualifying exchange and scope order.')
                require(r['use'] in {'credibility','responsive_credibility'},'Medical episodes cannot prove financial guilt by character.')
                first='D32-F01' if 'D32' in r['document_ids'] else 'D33-F01'
                require((r['actor']=='R_DEFENSE' and first in r['fact_ids']) or any(o['actor']=='R_DEFENSE' and o['decision']=='admitted' and o['record']=='trial' and o['charge_id']==r['charge_id'] and first in o['fact_ids'] for o in self.s['offers'].values()),'Responsive credibility admission requires the actual admitted defense inquiry, or a complete defense offer containing that inquiry and its response.')
            if decision=='admitted' and r['use']=='prior_statement_if_supported':
                require(a.get('analysis',{}).get('predicate_explained') is True and any('D19-F01' in e['fact_ids'] for e in self.s['exams'].values()),'Address the actual inconsistent-account predicate and opportunity; no automatic substantive use.')
            r.update(decision=decision,ruling_reason=a['reason'],ruling_basis=a.get('basis','reported_record'));return r
        if k=='close_evidence':
            require(st not in self.s['closures'] and not self.unresolved() and all(r['decision'] for r in self.s['offers'].values()) and all(r['decision'] for r in self.s['motions'].values()),'Resolve pending offers/motions/objections/questions before closing.')
            kind='preliminary' if st=='r1_close_preliminary_record' else 'trial'
            evidence=[self.offer_view(r) for r in self.s['offers'].values() if r['decision']=='admitted' and r['record']==kind and r['charge_id'] in self.live_counts()]
            snapshot=dict(stage=st,record=kind,owner=self.s['owner'],charge_ids=self.live_counts(),evidence=evidence)
            snapshot['sha256']=digest(snapshot);self.s['closures'][st]=snapshot;return snapshot
        if k=='move_sufficiency':
            require(st in self.s['closures'] and t in self.targets(role),'Use an actually closed live-count record.')
            require(not any(r['stage']==st and r['charge_id']==t for r in self.s['sufficiency'].values()),'This count/closure request is already filed.')
            key=f'SF{len(self.s["sufficiency"])+1:03}';self.s['sufficiency'][key]=dict(request_id=key,actor=role,charge_id=t,stage=st,record_sha256=self.s['closures'][st]['sha256'],reason=a.get('reason',''),decision=None);return self.s['sufficiency'][key]
        if k=='rule_sufficiency':
            r=self.s['sufficiency'].get(t);require(r and r['decision'] in {None,'reserved'},'Decide an actual pending/reserved request.')
            self.cite(role,a,laws=['L_PEN_1118_1']);options={'retain','acquit'} if st=='r4_verdict' else {'reserved'}
            require(a.get('decision') in options,'Use the declared reserve-until-final-stage protocol.')
            assert digest({k:v for k,v in self.s['closures'][r['stage']].items() if k!='sha256'})==r['record_sha256']
            r.update(decision=a['decision'],ruling_reason=a['reason']);return r
        if k=='rule_pattern':
            self.cite(role,a,laws=['L_PEN_186_11','L_HONIG_NO_FRAUD_REQUIRED'])
            require(t=='A01' and a.get('decision')=='not_submitted','The retained roster has only one qualifying fraud/embezzlement count; no extra qualifying conviction may be invented.')
            self.s['pattern_order']=dict(allegation_id='A01',decision=a['decision'],reason=a['reason'],qualifying_charged_counts=['C02'],
                basis='C01 has no material fraud/embezzlement element; retained count labels and multiple payment episodes cannot create a second charged qualifying conviction.')
            return self.s['pattern_order']
        if k=='settle_elements':
            require('r4_final_record' in self.s['closures'] and self.s['pattern_order'],'Close final proof and rule on A01 eligibility first.')
            self.s['elements_settled']=True;return dict(count_findings=COUNT_NAMES,charge_ids=self.live_counts(),owner=self.s['owner'])
        if k=='issue_instructions':
            require(self.s['elements_settled'],'Settle the count-specific requirements first.')
            self.s['instructions']=[copy.deepcopy(r) for r in self.instructions if set(r['charge_ids'])&set(self.live_counts())]
            for r in self.s['instructions']:r['legal_excerpts']=[{k:copy.deepcopy(self.access.laws[i][k]) for k in ['legal_id','text','effective','application_restrictions']} for i in r['legal_ids']]
            return dict(issued=[r['id'] for r in self.s['instructions']])
        if k=='vote':return self.record_vote(role,a)
        if k=='finalize_verdict':return self.finalize()
        require(False,'Unimplemented registered action.')
    def file_motion(self,role,target,a):
        st=self.stage['stage_id'];rule=self.motion_rules.get(target)
        require(rule and st in MOTION_WINDOWS.get(target,set()),'Use a current public motion identifier/window.')
        require(role=='R_PROSECUTOR' if target=='change_victim' else role in LAWYERS if target=='credibility_scope' else role=='R_DEFENSE','Use the motion role assigned by the public procedure.')
        self.cite(role,a,documents=rule['requires_read'],laws=rule['legal_ids'])
        count=a.get('charge_id');require(count in self.targets(role),'Specify a represented live count.')
        if target=='section_995':require('r1_close_preliminary_record' in self.s['closures'] and count=='C01','Use the closed C01 preliminary record.')
        if target=='credibility_scope':
            ex=self.s['exams'].get(a.get('exam_id'));needed='D32-F01' if a.get('basis')=='CEO_bias' else 'D33-F01' if a.get('basis')=='Barth_retaliation' else None
            require(ex and ex['actor']=='R_DEFENSE' and ex['stage']==st and needed in ex['fact_ids'],'Identify an actual current returned defense bias/retaliation exchange; reading alone opens no door.')
        key=f'MO{len(self.s["motions"])+1:03}';row=dict(motion_id=key,target=target,actor=role,charge_id=count,stage=st,reason=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]),decision=None,basis=a.get('basis'),exam_id=a.get('exam_id'))
        if target=='section_995':row['record_sha256']=self.s['closures']['r1_close_preliminary_record']['sha256']
        self.s['motions'][key]=row;return row
    def rule_motion(self,target,a):
        r=self.s['motions'].get(target);require(r and r['decision'] is None,'Decide an actual pending motion.')
        rule=self.motion_rules[r['target']];self.cite('R_JUDGE',a,documents=rule['requires_read'],laws=rule['legal_ids'])
        options={'section_995':{'retain','set_aside'},'change_victim':{'grant','grant_with_postponement','deny'},'limitations':{'timely','dismiss'},'credibility_scope':{'grant_limited','deny'},'pattern_eligibility':{'grant','deny'}}
        require(a.get('decision') in options[r['target']],'Use this motion-specific decision.')
        if r['target']=='section_995' and a['decision']=='set_aside':self.s['dispositions']['C01']='preliminary_set_aside'
        if r['target']=='limitations' and a['decision']=='dismiss':self.s['dispositions']['C02']='dismissed_on_limitations'
        if r['target']=='change_victim' and a['decision']!='deny':
            self.s['owner']='Hospital'
            if a['decision']=='grant_with_postponement':
                require(self.s['preparation_requests'],'An additional preparation order must link an actual request.')
                self.s['preparation_order']=dict(motion_id=target,request_ids=[v['request_id'] for v in self.s['preparation_requests']],effect='Additional current-source preparation window before trial; no invented historical adjournment date.')
        r.update(decision=a['decision'],ruling_reason=a['reason']);self.s['source_orders'][target]=copy.deepcopy(r);return r
    def offer_view(self,r):
        return dict(offer_id=r['offer_id'],doc_id=r['doc_id'],charge_id=r['charge_id'],use=r['use'],
            use_limit='Use only for this actual count/purpose ruling. The source remains an attributed reported account.',
            facts=[self.access.fact_view(f) for f in r['fact_ids']])
    def jury_evidence(self):return [self.offer_view(r) for r in self.s['offers'].values() if r['decision']=='admitted' and r['record']=='trial' and r['charge_id'] in self.live_counts()]
    def record_vote(self,role,a):
        require(not self.unresolved() and all(r['decision'] not in {None,'reserved'} for r in self.s['sufficiency'].values()),'Resolve pending requests and final applications first.')
        require(self.s['instructions'] is not None and self.s['pattern_order'],'Deliver settled instructions and the allegation eligibility order.')
        votes=a.get('votes');require(isinstance(votes,dict) and set(votes)==set(self.live_counts()) and role not in self.s['votes'],'Vote once, separately on actual live counts.')
        for e in self.jury_arguments():require(self.received(role,e),'Receive every current argument or correction before voting.')
        for count,r in votes.items():
            available={f['fact_id'] for e in self.jury_evidence() if e['charge_id']==count for f in e['facts']}
            proof={f['fact_id'] for e in self.jury_evidence() if e['charge_id']==count and e['use'] not in {'credibility','responsive_credibility'} for f in e['facts']}
            require(r.keys()=={'decision','fact_ids','findings','reason'} and r['decision'] in {'guilty','not_guilty'} and identifiers(r['fact_ids']) and set(r['fact_ids'])<=available and isinstance(r['reason'],str) and r['reason'].strip(),'Use admitted count-specific proof and an English explanation.')
            require(set(r['findings'])==(set(COUNT_NAMES[count]) if r['decision']=='guilty' else set()),'Address each positive count finding separately.')
            for finding in r['findings'].values():require(finding.keys()=={'fact_ids','reason'} and identifiers(finding['fact_ids']) and finding['fact_ids'] and set(finding['fact_ids'])<=proof and finding['reason'].strip(),'Positive element findings cannot rest only on credibility/character material.')
        extra=a.get('allegations',{});expected={'A02'} if votes.get('C02',{}).get('decision')=='guilty' else set()
        require(isinstance(extra,dict) and set(extra)==expected,'A02 requires its own finding only with a C02 conviction; A01 is not submitted.')
        if expected:
            e=extra['A02'];proof={f['fact_id'] for r in self.jury_evidence() if r['charge_id']=='C02' and r['use'] not in {'credibility','responsive_credibility'} for f in r['facts']}
            require(e.keys()=={'decision','fact_ids','reason'} and type(e['decision']) is bool and identifiers(e['fact_ids']) and set(e['fact_ids'])<=proof and (e['fact_ids'] or not e['decision']) and e['reason'].strip(),'Give a separate supported intentional-taking/amount explanation.')
        self.s['votes'][role]=copy.deepcopy(votes);self.s['allegation_votes'][role]=copy.deepcopy(extra);return dict(recorded=True,charge_ids=list(votes))
    def finalize(self):
        require(self.s['verdict'] is None and self.s['instructions'] is not None and self.s['pattern_order'] and not self.unresolved(),'Complete instructions and actual requests before finalization.')
        require(all(r['decision'] not in {None,'reserved'} for r in self.s['sufficiency'].values()) and all(r['decision'] is not None for r in self.s['arguments']),'Complete pending final applications/argument review.')
        require(not self.live_counts() or set(self.s['votes'])==self.jurors,'Each actual juror must vote on submitted counts.')
        result=copy.deepcopy(self.s['dispositions'])
        for r in self.s['sufficiency'].values():
            if r['decision']=='acquit':result[r['charge_id']]='court_acquittal'
        for count in self.live_counts():
            values={r[count]['decision'] for r in self.s['votes'].values()};result[count]=next(iter(values)) if len(values)==1 else 'no_unanimous_verdict'
        allegations={'A01':'not_submitted_by_legal_order'}
        if result.get('C02')=='guilty':
            values={r['A02']['decision'] for r in self.s['allegation_votes'].values() if 'A02' in r}
            allegations['A02']=next(iter(values)) if len(values)==1 and len(self.s['allegation_votes'])==6 else 'no_unanimous_finding'
        else:allegations['A02']='not_reached'
        self.s['allegation_dispositions']=allegations;self.s['verdict']=result;return result
    def completion(self):
        stages=[r['data']['stage_id'] for r in self.s['events'] if r['kind']=='stage_entered']
        return dict(complete=self.s['verdict'] is not None and stages==[r['stage_id'] for r in self.access.stages],stages=stages,rounds=4)

from .guards import GuardedCourt
class Court(GuardedCourt,BaseCourt):
    """Registered four-round source/effect court with scoped guards."""
    pass
