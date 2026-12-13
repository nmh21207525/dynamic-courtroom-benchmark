"""Atomic, role-bound actions and hash-chained events; no merits rule here."""
import copy,hashlib,json
from .access import AccessRejected,COURT,LAWYERS,require
ACCESS={'read_document','read_law','request_discovery','interview_client','investigate'}
PRIVATE={'read_document','read_law','interview_client','investigate','write_artifact'}
FIELDS={'action','target','reason','documents','law_ids','charge_id','use','exam_id','fact_ids','decision','basis','analysis','votes','question_fact_ids','party','alternatives','allegations','routes','standard','mode','scope','eligible','limits'}
def digest(v):return hashlib.sha256(json.dumps(v,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
def identifiers(v):return isinstance(v,list) and all(isinstance(x,str) for x in v) and len(v)==len(set(v))
def english(v):
    raw=json.dumps(v,ensure_ascii=False);ranges=[(0x2E80,0x303F),(0x31C0,0x31EF),(0x3400,0x9FFF),(0xF900,0xFAFF),(0xFF01,0xFF60),(0x20000,0x323AF)]
    require(not any(a<=ord(c)<=b for c in raw for a,b in ranges),'Use English text and punctuation.')
class CourtPrimitives:
    def session(self,role):return self.access.issue_session(role,self._issuer)
    def emit(self,kind,actor,data,audience=COURT):
        r=dict(event_id=f'EV{len(self.s["events"])+1:05}',kind=kind,actor=actor,stage=self.stage['stage_id'],data=copy.deepcopy(data),audience=sorted(audience),previous_hash=self.s['head']);r['hash']=digest(r);self.s['events'].append(r);self.s['head']=r['hash'];return r
    def cite(self,role,a,documents=(),laws=(),private=False):
        ds=a.get('documents',[]);ls=a.get('law_ids',[])
        require(identifiers(ds) and set(documents)<=set(ds)<=set(self.access.state['read'][role]),'Cite sources actually read by this recipient.')
        require(private or all(self.access.docs[d]['privacy']!='defense_only' for d in ds),'Private preparation cannot be offered or disclosed through this action.')
        require(identifiers(ls) and set(laws)<=set(ls)<=set(self.access.state['law_read'][role]),'Cite legal excerpts actually read by this recipient.')
    def pending(self):return any(r['status']=='pending' for r in self.s['objections'].values())
    def act(self,session,a,answer=None):
        role=self.access.actor(session);require(isinstance(a,dict) and a.keys()<=FIELDS,'Use authorized public action fields.');english(a);kind=a.get('action');require(kind in self.allowed(role),'Action unavailable to this role or phase.')
        require(a.get('target') is None or isinstance(a['target'],str),'Use a public text identifier.')
        if kind not in ACCESS|{'advance','close_evidence','finalize_verdict','move_sufficiency','close_calendar'}:require(isinstance(a.get('reason'),str) and a['reason'].strip(),'Supply an English question or reason.')
        before=copy.deepcopy(self.s)
        try:
            if role=='R_DEFENSE':
                require(self.s['defense_actions']<self.manifest['budget']['max_actions'],'Defense action budget exhausted.');self.s['defense_actions']+=1
                if kind not in {'read_document','read_law'}:
                    st=self.stage['stage_id'];cost=1 if kind in {'examine','file_motion','write_artifact'} else .5
                    require(self.s['slots_used'].get(st,0)<self.stage['slots'] and self.s['hours_used']+cost<=self.manifest['budget']['pretrial_hours'],'Stage or time budget exhausted.')
                    self.s['slots_used'][st]=self.s['slots_used'].get(st,0)+1;self.s['hours_used']+=cost
            result=self._act(session,role,kind,a.get('target'),a)
            audience={role} if kind in PRIVATE|{'vote','vote_counts','acknowledge_argument'} else COURT
            self.emit('accepted_action',role,a,audience)
            if kind not in ACCESS|{'advance','write_artifact'}:self.emit(kind,role,result,audience)
            return copy.deepcopy(result)
        except Exception:self.s=before;self.rebind();raise
