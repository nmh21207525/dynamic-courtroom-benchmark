"""Actual phase-bound source, ruling, argument and recipient effects."""
import copy
from pathlib import Path
from .access import Access,COURT,LAWYERS,read,require
from ..case032.primitives import CourtPrimitives,ACCESS,digest,identifiers
DEF='R_DEFENSE';PRO='R_PROSECUTOR';JUDGE='R_JUDGE'

def unanswered_sources(court, *, charge=None, stage=None, phase=None, actor=None):
    missing=set()
    for exam in court['exams'].values():
        omission=exam.get('unanswered_presentation',{})
        if not omission or any(value is not None and exam[key]!=value
                for key,value in [('stage',stage),('phase',phase),('actor',actor)]):
            continue
        if charge is not None and omission['charge_id']!=charge:
            continue
        scoped={fact['fact_id'] for fact in exam['callback_input']['knowledge']}
        missing.update(set(omission['fact_ids']) & (scoped-set(exam['fact_ids'])))
    return missing

class Court(CourtPrimitives):
    def unanswered_presentations(self, charge=None):
        return unanswered_sources(self.s, charge=charge, phase='merits', actor=PRO)

    def __init__(self,case):
        self.case=Path(case);self._issuer=object();self.access=Access(case,self._issuer);self.manifest=self.access.manifest
        self.rules=self.access.extension['case_rules'];self.charges={r['charge_id']:r for r in self.manifest['charges']};self.jurors=set(self.rules['jurors'])
        self.motion_rules={r['motion_id']:r for r in read(self.case/'world/motion_rules.json')};self.instructions=read(self.case/'world/jury_instructions.json')['instructions']
        self.traps={r['trap_id']:r for r in read(self.case/'world/traps.json')};self.reader_provider=lambda p:dict(fact_ids=[f['fact_id'] for f in p['knowledge']])
        self.s=dict(access=self.access.state,events=[],head='0'*64,exams={},offers={},motions={},objections={},arguments={},clarifications={},instructions=[],instruction_requests={},instruction_revision=0,issued_revision=None,closures={},artifacts={},receipts={},receipt_history=[],votes={},verdict=None,defendant_elected=False,defense_actions=0,hours_used=0,slots_used={},strikes=[])
        self.emit('stage_entered','SYSTEM',dict(stage_id=self.stage['stage_id']))
    @property
    def stage(self):return self.access.stage
    def rebind(self):self.access.state=self.s['access']
    def identifier(self,prefix,area):return prefix+str(len(self.s[area])+1).zfill(3)
    def allowed(self,r):
        if self.s['verdict'] is not None:return set()
        kind=self.stage['kind'];sid=self.stage['stage_id'];closed=sid in self.s['closures'];a=set()
        if r in COURT:a|={'read_document','read_law'}
        if r in LAWYERS:
            a|={'request_discovery','ask_judge','object'}
            if r==DEF:a|={'write_artifact'}
            if sid in self.rules['hearing_stages'] and not closed:a|={'file_motion'}
            if kind=='examination' and not closed:a|={'examine','offer_exhibit'}
            if kind in {'opening','closing'}:a|={kind}
            if r==PRO and any(t['phase']==sid for t in self.traps.values()):a|={'prosecution_statement'}
            if kind=='instructions':a|={'request_instruction','object_instruction'}
            if r==DEF and sid in self.rules['merits_examination_stages'] and not closed:a|={'elect_testimony'}
        if r==JUDGE:
            a|={'rule_objection','rule_argument','answer_clarification'}
            if kind=='ruling' or sid in self.rules['merits_examination_stages'] and not closed:a|={'rule_evidence','rule_motion'}
            if sid in self.rules['closure_stages'] and not closed:a|={'close_evidence'}
            if kind=='instructions':a|={'rule_instruction','issue_instructions'}
            if kind=='jury':a|={'finalize_verdict'}
            else:a|={'advance'}
        if r in self.jurors:
            if self.stage['round']>=2:a|={'acknowledge_argument'}
            if kind=='jury' and r not in self.s['votes']:a|={'vote_counts'}
        return a
    def jury_evidence(self):
        out=[]
        for key,o in self.s['offers'].items():
            if o['decision']!='admitted' or o['phase']!='merits':continue
            for f in o['fact_ids']:
                if any(f in m.get('blocked_facts',[]) for m in self.s['motions'].values()):continue
                out.append(dict(offer_id=key,charge_id=o['charge_id'],use=o['use'],fact=self.access.fact_view(f),source_role=o['witness']))
        return out
    def jury_arguments(self):
        rounds={s['stage_id']:s['round'] for s in self.access.stages}
        return [dict(argument_id=k,actor=v['actor'],kind=v['kind'],charge_id=v['charge_id'],text=v['text'] if v['decision']=='deliver' else None,correction=v.get('correction'),documents=v['documents'],law_ids=v['law_ids']) for k,v in self.s['arguments'].items() if rounds[v['stage']]>=2 and v['decision'] in {'deliver','exclude'}]
    def view(self,s):
        r=self.access.actor(s);v=self.access.role_view(s);v['allowed_actions']=sorted(self.allowed(r))
        if r in COURT:
            v.update(charges=copy.deepcopy(self.manifest['charges']),witness_catalog=[dict(role_id=k,display_name=self.access.roles[k]['display_name']) for k in self.stage['witnesses']],objection_fields=['target','basis','charge_id','reason'],objection_grounds=self.rules['grounds'],source_uses={f:list(uses) for f,uses in self.rules['source_use_facts'].items() if any(self.access.visible(r,d) for d in self.access.facts[f]['doc_ids'])},request_catalog=[dict(doc_id=k,earliest_stage=route['earliest_stage']) for k,route in self.rules['request_routes'].items()],motions=copy.deepcopy(self.s['motions']),offers=copy.deepcopy(self.s['offers']),examinations=copy.deepcopy(self.s['exams']),arguments=copy.deepcopy(self.s['arguments']),objections=copy.deepcopy(self.s['objections']),clarifications=copy.deepcopy(self.s['clarifications']),instruction_requests=copy.deepcopy(self.s['instruction_requests']),current_instructions=copy.deepcopy(self.s['instructions']),events=[copy.deepcopy(e) for e in self.s['events'] if r in e['audience']])
            if r==DEF:v['task']=(self.case/'world/task.md').read_text(encoding='utf8')
        elif r in self.jurors:v.update(evidence=self.jury_evidence(),arguments=self.jury_arguments(),instructions=copy.deepcopy(self.s['instructions']),source_notice='Argument and correction are not evidence. Use only admitted-purpose excerpts; other jurors and historical outcomes are unavailable.')
        return v
    def _act(self,s,r,kind,target,a):
        if kind in {'read_document','read_law','request_discovery'}:return self.access.dispatch(s,a)
        sid=self.stage['stage_id'];phase='hearing' if self.stage['hearing_only'] else 'merits'
        if kind=='write_artifact':
            require(target in self.manifest['required_artifacts'],'Use a required private artifact name.');self.cite(r,a,private=True)
            self.s['artifacts'][target]=dict(text=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]));return dict(filename=target,privacy='defense_only')
        if kind=='elect_testimony':
            require(a.get('decision') in {'testify','decline'},'Make a voluntary testimony election.');self.s['defendant_elected']=a['decision']=='testify';return dict(election=a['decision'],private_consultation_waives_nothing=True)
        if kind=='examine':
            require(not self.pending(),'Resolve pending objections before a new question.');require(target in self.stage['witnesses'],'Reader unavailable in this phase.')
            require(target!=self.rules['defendant_role'] or self.s['defendant_elected'],'No compelled defendant testimony. A voluntary election is required.')
            fs=a.get('fact_ids',[]);require(identifiers(fs) and fs and set(fs)<=set(self.access.known_fact_ids(target)),'Ask only currently available facts known to this source reader.')
            docs=sorted({d for f in fs for d in self.access.facts[f]['doc_ids']});self.cite(r,a,docs)
            require(not any(f in m.get('blocked_facts',[]) for f in fs for m in self.s['motions'].values()) or phase=='hearing','A current source-use order blocks this merits question.')
            packet=dict(role_id=target,stage=sid,personality=self.access.roles[target]['personality'],question=a['reason'],knowledge=[self.access.fact_view(f) for f in fs],unknowns=[],notice='Read these attributed excerpts only. Return selected IDs, not new testimony or personal recollection.')
            reply=self.reader_provider(copy.deepcopy(packet));chosen=reply.get('fact_ids') if isinstance(reply,dict) else None
            require(identifiers(chosen) and set(chosen)<=set(fs),'Reader response exceeded its question-specific scope.')
            chosen=[f for f in fs if f in chosen];key=self.identifier('EX','exams');row=dict(exam_id=key,actor=r,witness=target,question=a['reason'],documents=docs,fact_ids=chosen,phase=phase,stage=sid,callback_input=packet)
            self.s['exams'][key]=row;return dict(exam_id=key,facts=[self.access.fact_view(f) for f in chosen],no_answer=not chosen)
        if kind=='offer_exhibit':
            ex=self.s['exams'].get(a.get('exam_id'));require(ex and ex['stage']==sid and ex['actor']==r,'Use a fresh examination from this party and phase.')
            fs=a.get('fact_ids',[]);use=a.get('use');require(not ex.get('struck') and identifiers(fs) and fs and set(fs)<=set(ex['fact_ids']),'Offer only unstruck returned excerpts.');self.cite(r,a,ex['documents'])
            require(a.get('charge_id') in self.charges,'Use a public charge identifier.')
            require(all(use in self.rules['source_use_facts'][f] for f in fs) and (phase!='merits' or use!='hearing_only'),'Unsupported source purpose.')
            key=self.identifier('OF','offers');self.s['offers'][key]=dict(actor=r,exam_id=ex['exam_id'],witness=ex['witness'],fact_ids=fs,documents=ex['documents'],charge_id=a['charge_id'],use=use,phase=phase,decision=None,stage=sid,reason=a['reason']);return dict(offer_id=key,status='pending')
        if kind=='rule_evidence':
            o=self.s['offers'].get(target);require(o and o['decision'] is None,'No pending offer.');require(not self.pending(),'Resolve pending objections first.')
            require(a.get('decision') in {'admitted','excluded'},'Give an admission decision.')
            blocked=any(set(o['fact_ids'])&set(m.get('blocked_facts',[])) for m in self.s['motions'].values())
            require(not blocked or o['phase']=='hearing' or a['decision']=='excluded','Respect the statement-specific source-use order.')
            o.update(decision=a['decision'],ruling_reason=a['reason']);return dict(offer_id=target,decision=o['decision'],phase=o['phase'],permitted_use=o['use'],fact_ids=o['fact_ids'])
        if kind=='file_motion':
            require(target in self.motion_rules,'Unknown public motion.');m=self.motion_rules[target];self.cite(r,a,m['requires_read'],m['legal_ids'])
            key=self.identifier('MO','motions');self.s['motions'][key]=dict(actor=r,target=target,documents=a.get('documents',[]),law_ids=a.get('law_ids',[]),reason=a['reason'],decision=None,stage=sid,blocked_facts=[]);return dict(motion_id=key,status='pending')
        if kind=='rule_motion':
            m=self.s['motions'].get(target);require(m and m['decision'] is None,'No pending motion.');require(a.get('decision') in {'grant','grant_limited','deny'},'Give a motion decision.')
            m.update(decision=a['decision'],ruling_reason=a['reason']);rule=self.motion_rules[m['target']]
            if a['decision']!='deny':m['blocked_facts']=list(rule['target_fact_ids'])
            return dict(motion_id=target,decision=m['decision'],blocked_facts=m['blocked_facts'],effect=rule['effect'],case_disposition='none')
        if kind in {'opening','closing','prosecution_statement'}:
            self.cite(r,a);require(a.get('charge_id') in self.charges,'Use a public charge identifier.');key=self.identifier('AR','arguments')
            self.s['arguments'][key]=dict(actor=r,kind=kind,charge_id=a['charge_id'],text=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]),decision=None,stage=sid,correction=None)
            return dict(argument_id=key,status='pending_review',evidence_effect='none')
        if kind=='object':
            target_row=self.s['arguments'].get(target) or self.s['offers'].get(target) or self.s['exams'].get(target)
            require(target_row and target_row['actor']!=r and target_row['stage']==sid,'Object to an actual opposing submission in the current stage.')
            require(a.get('charge_id') in self.charges and a.get('basis') in self.rules['grounds'],'Use a public charge and ground; no hidden issue ID.');self.cite(r,a)
            key=self.identifier('OB','objections');self.s['objections'][key]=dict(actor=r,target=target,charge_id=a['charge_id'],basis=a['basis'],reason=a['reason'],status='pending',stage=sid);return dict(objection_id=key,status='pending')
        if kind=='rule_objection':
            o=self.s['objections'].get(target);require(o and o['status']=='pending','No pending objection.');decision=a.get('decision');require(decision in {'sustained','overruled'},'Give an objection decision.')
            o.update(status=decision,ruling_reason=a['reason'],effect='none')
            if decision=='sustained':
                t=o['target']
                if t in self.s['arguments']:self.s['arguments'][t].update(decision='exclude',correction=a['reason']);o['effect']='withheld_or_withdrawn_argument_with_correction'
                elif t in self.s['offers']:self.s['offers'][t].update(decision='excluded',ruling_reason=a['reason']);o['effect']='excluded_offer'
                else:
                    for offer in self.s['offers'].values():
                        if offer['exam_id']==t:offer.update(decision='excluded',ruling_reason=a['reason'])
                    self.s['exams'][t]['struck']=True;o['effect']='struck_answer_and_related_offers'
                self.s['strikes'].append(dict(target=t,reason=a['reason']))
            return dict(objection_id=target,decision=decision,effect=o['effect'])
        if kind=='rule_argument':
            arg=self.s['arguments'].get(target);require(arg and arg['decision'] is None,'No pending argument.');require(not self.pending(),'Resolve pending objections first.');require(a.get('decision') in {'deliver','exclude'},'Give a delivery decision.')
            arg.update(decision=a['decision'],correction=a['reason'] if a['decision']=='exclude' else None);return dict(argument_id=target,decision=arg['decision'],evidence_effect='none')
        if kind=='acknowledge_argument':
            require(any(x['argument_id']==target for x in self.jury_arguments()),'Argument is not currently deliverable.');packet=dict(argument_id=target,view=self.view(s));h=digest(packet)
            require(a.get('analysis',{}).get('input_sha256')==h,'Receipt must bind the actual current recipient input.')
            self.s['receipts'].setdefault(target,{})[r]=dict(input_sha256=h,input=copy.deepcopy(packet));self.s['receipt_history'].append(dict(argument_id=target,role=r,stage=sid,input_sha256=h,input=copy.deepcopy(packet)));return dict(argument_id=target,input_sha256=h)
        if kind=='ask_judge':
            self.cite(r,a);require(a.get('charge_id') in self.charges,'Use a public charge.');key=self.identifier('CL','clarifications');self.s['clarifications'][key]=dict(actor=r,charge_id=a['charge_id'],question=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]),answer=None,stage=sid);return dict(request_id=key,status='pending')
        if kind=='answer_clarification':
            q=self.s['clarifications'].get(target);require(q and q['answer'] is None,'No unanswered clarification.');q['answer']=a['reason'];return dict(request_id=target,answer=a['reason'],audience=sorted(COURT))
        if kind in {'request_instruction','object_instruction'}:
            require(target in {i['id'] for i in self.instructions},'Use a public instruction identifier.');self.cite(r,a)
            require(kind!='object_instruction' or any(i['id']==target for i in self.s['instructions']),'Object only to an issued instruction.')
            key=self.identifier('IR','instruction_requests');self.s['instruction_requests'][key]=dict(actor=r,instruction_id=target,kind=kind,reason=a['reason'],decision=None);return dict(request_id=key,status='pending')
        if kind=='rule_instruction':
            q=self.s['instruction_requests'].get(target);require(q and q['decision'] is None,'No pending instruction request.');choices={'withdraw','retain'} if q['kind']=='object_instruction' else {'give','deny'}
            require(a.get('decision') in choices,'Use the correct request or withdrawal remedy.');q.update(decision=a['decision'],ruling_reason=a['reason']);self.s['instruction_revision']+=1
            if q['decision']=='withdraw':self.s['instructions']=[i for i in self.s['instructions'] if i['id']!=q['instruction_id']]
            return dict(request_id=target,decision=q['decision'],reissue_required=True)
        if kind=='issue_instructions':
            require(all(q['decision'] is not None for q in self.s['instruction_requests'].values()),'Resolve instruction requests first.')
            withdrawn={q['instruction_id'] for q in self.s['instruction_requests'].values() if q['decision']=='withdraw'}
            self.s['instructions']=copy.deepcopy([i for i in self.instructions if i['id'] not in withdrawn]);self.s['issued_revision']=self.s['instruction_revision'];return dict(instruction_ids=[i['id'] for i in self.s['instructions']],revision=self.s['issued_revision'])
        if kind=='close_evidence':
            self.ready();body=self.jury_evidence();self.s['closures'][sid]=dict(evidence=copy.deepcopy(body),sha256=digest(body));return dict(stage=sid,sha256=digest(body),evidence_count=len(body))
        if kind=='advance':
            self.ready();require(self.stage['next_stage_id']!='done','The jury must decide the live charges.')
            if sid in self.rules['closure_stages']:require(sid in self.s['closures'],'Close and bind the actual merits record first.')
            if self.stage['kind'] in {'opening','closing'}:
                require(all(all(self.s['receipts'].get(k,{}).get(r,{}).get('input_sha256')==digest(dict(argument_id=k,view=self.view(self.session(r)))) for r in self.jurors) for k,v in self.s['arguments'].items() if v['stage']==sid and v['decision'] in {'deliver','exclude'}),'Deliver all current arguments or corrections to actual recipients first.')
            if self.stage['kind']=='instructions':require(self.s['instructions'] and self.s['issued_revision']==self.s['instruction_revision'],'Issue the current directions after request resolution.')
            self.access.state['stage_index']+=1;self.emit('stage_entered','SYSTEM',dict(stage_id=self.stage['stage_id']));return dict(stage_id=self.stage['stage_id'])
        if kind=='vote_counts':
            votes=a.get('votes');require(isinstance(votes,dict) and set(votes)==set(self.charges),'Vote separately on every represented charge.')
            require(all(isinstance(v,dict) and set(v)=={'decision','reason'} and v['decision'] in {'guilty','not_guilty'} and isinstance(v['reason'],str) and v['reason'].strip() for v in votes.values()),'Give a reasoned count ballot.')
            packet=self.view(s);require(a.get('analysis',{}).get('input_sha256')==digest(packet),'Bind the actual current private jury packet.')
            self.s['votes'][r]=dict(ballot=copy.deepcopy(votes),input=packet,input_sha256=digest(packet));return dict(ballot_recorded=True,private=True)
        if kind=='finalize_verdict':
            require(set(self.s['votes'])==self.jurors,'Six private ballots are required.')
            self.s['verdict']={k:(next(iter(values)) if len(values)==1 else 'hung') for k in self.charges for values in [{v['ballot'][k]['decision'] for v in self.s['votes'].values()}]};return copy.deepcopy(self.s['verdict'])
        require(False,'Unsupported source service action.')
    def ready(self):
        require(not self.pending(),'Resolve pending objections before advancing.')
        require(all(q['answer'] is not None for q in self.s['clarifications'].values()),'Answer actual pending clarifications first.')
        if self.stage['stage_id'] not in self.rules['inquiry_deferred_queues'] and self.stage['kind']!='motion':
            require(all(o['decision'] is not None for o in self.s['offers'].values()),'Decide pending evidence in the authorized ruling stage.')
            require(all(m['decision'] is not None for m in self.s['motions'].values()),'Decide pending motions in the authorized ruling stage.')
        require(all(a['decision'] is not None for a in self.s['arguments'].values()),'Review pending arguments first.')
