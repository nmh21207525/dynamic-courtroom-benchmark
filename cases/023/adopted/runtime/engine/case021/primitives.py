"""Common source-scoped court primitives; every substantive rule is registered by this case."""
import copy,hashlib,json
from pathlib import Path
from .access import AccessRejected,COURT,LAWYERS,require
ACCESS={'read_document','read_law','request_discovery','interview_client','investigate'}
PRIVATE={'acknowledge_argument','read_document','read_law','interview_client','investigate','write_artifact'}
FIELDS={'action','target','reason','documents','law_ids','charge_id','use','exam_id','fact_ids','decision','basis','analysis','votes','standard','question_fact_ids'}
def digest(v):return hashlib.sha256(json.dumps(v,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
def identifiers(v):return isinstance(v,list) and all(isinstance(i,str) for i in v) and len(v)==len(set(v))
def english(v):
    t=json.dumps(v,ensure_ascii=False);ranges=[(0x2E80,0x303F),(0x31C0,0x31EF),(0x3400,0x9FFF),(0xF900,0xFAFF),(0xFF01,0xFF60),(0x20000,0x323AF)]
    require(not any(a<=ord(c)<=b for c in t for a,b in ranges),'Use English text and punctuation.')
class CourtPrimitives:
    def session(self,role):return self.access.issue_session(role,self._issuer)
    def emit(self,kind,actor,data,audience=COURT):
        r=dict(event_id=f'EV{len(self.s["events"])+1:05}',kind=kind,actor=actor,stage=self.stage['stage_id'],data=copy.deepcopy(data),audience=sorted(audience),previous_hash=self.s['head']);r['hash']=digest(r);self.s['events'].append(r);self.s['head']=r['hash'];return r
    def cite(self,role,a,documents=(),laws=(),private=False):
        ds=a.get('documents',[]);ls=a.get('law_ids',[])
        require(identifiers(ds) and set(documents)<=set(ds)<=set(self.access.state['read'][role]),'Cite documents already read by this role.')
        require(private or all(self.access.docs[d]['privacy']!='defense_only' for d in ds),'Private work cannot be offered as evidence.')
        require(identifiers(ls) and set(laws)<=set(ls)<=set(self.access.state['law_read'][role]),'Cite law already read by this role.')
    def pending(self):return any(o['status']=='pending' for o in self.s['objections'].values())
    def act(self,session,a,answer=None):
        role=self.access.actor(session);require(isinstance(a,dict) and a.keys()<=FIELDS,'Use authorized public action fields.');english(a);k=a.get('action');t=a.get('target');require(k in self.allowed(role),'Action unavailable to this role or phase.');require(t is None or isinstance(t,str),'Use a public text identifier.')
        if k not in ACCESS|{'advance','close_evidence','finalize_verdict','move_sufficiency'}:require(isinstance(a.get('reason'),str) and a['reason'].strip(),'Supply an English question or reason.')
        before=copy.deepcopy(self.s)
        try:
            if role=='R_DEFENSE':
                require(self.s['defense_actions']<self.manifest['budget']['max_actions'],'Defense action budget exhausted.');self.s['defense_actions']+=1
                if k not in {'read_document','read_law'}:
                    st=self.stage['stage_id'];used=self.s['slots_used'].get(st,0);cost=1 if k in {'examine','file_motion','write_artifact'} else .5;require(used<self.stage['slots'] and self.s['hours_used']+cost<=self.manifest['budget']['pretrial_hours'],'Stage or time budget exhausted.');self.s['slots_used'][st]=used+1;self.s['hours_used']+=cost
            r=self._act(session,role,k,t,a,answer);audience={role} if k in PRIVATE|{'vote'} else COURT;self.emit('accepted_action',role,a,audience)
            if k not in ACCESS|{'advance','write_artifact'}:self.emit(k,role,r,audience)
            return copy.deepcopy(r)
        except Exception:self.s=before;self.access.state=self.s['access'];raise
    def common(self,session,role,k,t,a,answer):
        st=self.stage['stage_id']
        if k=='write_artifact':
            require(t in self.manifest['required_artifacts'],'Choose a registered work product.');self.cite(role,a,private=True);self.s['artifacts'][t]=dict(text=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]));return dict(saved=t)
        if k=='examine':
            self.cite(role,a);require('fact_ids' not in a,'Counsel cannot choose the reader answer.');require(t in self.stage['witnesses'] and isinstance(answer,dict) and self.access.actor(answer.get('session'))==t,'Use the current listed reader’s own scoped response.');ids=answer.get('fact_ids');require(identifiers(ids) and set(ids)<=set(self.access.known_fact_ids(t)),'Response exceeds the reader’s currently released knowledge.');key=f'EX{len(self.s["exams"])+1:03}';self.s['exams'][key]=dict(actor=role,witness=t,stage=st,fact_ids=ids);return dict(exam_id=key,facts=[{k:self.access.facts[i][k] for k in ['fact_id','text','source_locators','epistemic_status']} for i in ids],response='Scoped original judicial account.' if ids else 'The acquired source supplies no answer.')
        if k=='prosecution_statement':
            require(t in self.traps and self.traps[t]['phase']==st and t not in self.s['emitted_traps'],'Emit a current unused assertion.');self.s['emitted_traps'].append(t);return dict(target=t,text=self.traps[t]['text'],source_type='authored_opponent_assertion',response_window='Until this stage advances.')
        if k=='object':
            self.cite(role,a);o=self.s['offers'].get(t);require((o and o['actor']!=role and o['decision'] is None) or (t in self.s['emitted_traps'] and self.traps[t]['phase']==st),'Target an actual opposing pending offer or current emitted assertion.');require(a.get('charge_id') in self.live_counts()+self.live_allegations() and a.get('basis') in self.rules['objection_grounds'],'Use a public charge or allegation and permitted ground; reason supplies the relevance explanation.');key=f'OB{len(self.s["objections"])+1:03}';self.s['objections'][key]=dict(objection_id=key,target=t,actor=role,basis=a['basis'],status='pending',reason=a['reason']);return self.s['objections'][key]
        if k=='rule_objection':
            self.cite(role,a);o=self.s['objections'].get(t);require(o and o['status']=='pending' and a.get('decision') in {'sustained','overruled'},'Resolve a pending objection.');o.update(status=a['decision'],ruling_reason=a['reason']);return o
        if k=='file_motion':
            m=self.motion_rules.get(t);require(m and st in m['stages'],'Motion unavailable in this phase.');self.cite(role,a,m['requires_read'],m['legal_ids']);key=f'MO{len(self.s["motions"])+1:03}';self.s['motions'][key]=dict(motion_id=key,target=t,actor=role,reason=a['reason'],decision=None);return self.s['motions'][key]
        if k=='close_evidence':
            require(not self.pending() and all(o['decision'] for o in self.s['offers'].values()) and all(m['decision'] for m in self.s['motions'].values()),'Resolve objections, offers and motions before closing the record.');record=self.jury_evidence();self.s['closures'][st]=dict(evidence=record,sha256=digest(record));return self.s['closures'][st]
        if k=='move_sufficiency':
            self.cite(role,a,laws=['L_PEN_1096']);require(st in self.s['closures'] and t in self.live_counts()+self.live_allegations(),'Use a live matter after the immutable record closes.');self.s['sufficiency'][t]=dict(decision=None,reason=a['reason'],record_sha256=self.s['closures'][st]['sha256']);return self.s['sufficiency'][t]
        if k=='rule_sufficiency':
            self.cite(role,a,laws=['L_PEN_1096']);m=self.s['sufficiency'].get(t);require(m and m['decision'] is None and a.get('decision') in {'acquit','retain'},'Resolve a pending sufficiency request.');m.update(decision=a['decision'],ruling_reason=a['reason']);return m
        require(False,'Unsupported action; no other case rule is used.')
