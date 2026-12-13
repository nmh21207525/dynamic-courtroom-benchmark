"""Capability-bound Andersen source and question access; no whole-case model view."""
import copy
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

def _under(path,root):
    try:path.relative_to(root);return True
    except ValueError:return False

LAWYERS=frozenset({'R_DEFENSE','R_PROSECUTOR'})
COURT=LAWYERS|{'R_JUDGE'}
class AccessRejected(ValueError):pass
def require(value,message):
    if not value:raise AccessRejected(message)
def read(path):return json.loads(Path(path).read_text(encoding='utf8'))
@dataclass(frozen=True)
class Session:
    role:str
    capability:object

class AccessController:
    def __init__(self,case,issuer):
        self.case=Path(case).resolve();self.world=self.case/'world';self._issuer=issuer
        self.manifest=read(self.world/'manifest.json');self.extension=read(self.case/'source_reference/case_extension.json')
        self.manifest.update({k:v for k,v in self.extension['source_manifest'].items() if k not in self.manifest})
        require(self.manifest['case_id']==self.extension['case_id']=='CA-PILOT-024','Use the registered Andersen case.')
        self.stages=read(self.world/'procedure.json')
        for st in self.stages:st.update(self.extension['stage_extensions'][st['stage_id']])
        self.docs={d['doc_id']:d for d in read(self.world/'documents_index.json')}
        self.facts={r['fact_id']:r for r in map(json.loads,(self.world/'facts.jsonl').read_text(encoding='utf8').splitlines())}
        self.roles={r['role_id']:r for r in (read(p) for p in (self.world/'roles').glob('*.json'))}
        for k,r in self.docs.items():r.update(self.extension['document_extensions'][k])
        for k,r in self.facts.items():r.update(self.extension['fact_extensions'][k])
        for k,r in self.roles.items():
            r.update(self.extension['role_extensions'][k]);r['role_type']='juror' if k.startswith('R_JUROR_') else r['kind']
        self.laws={r['legal_id']:r for r in map(json.loads,(self.case/'legal_corpus/corpus.jsonl').read_text(encoding='utf8').splitlines())}
        for k,r in self.laws.items():
            r.update(self.extension['law_extensions'][k]);require(r['effective']<=r['law_cutoff']<=self.manifest['law_cutoff'] and hashlib.sha256(r['text'].encode()).hexdigest()==r['text_sha256'],'Invalid law text or clock.')
        self.paths={}
        for k,r in self.docs.items():
            p=(self.world/r['path']).resolve();require(_under(p,self.world/'documents') and p.is_file(),'Invalid document path.');self.paths[k]=p
        self._keys={k:object() for k in self.roles}
        self.state=dict(stage_index=0,disclosed=list(self.manifest['initial_documents']),read={r:[] for r in COURT},law_read={r:[] for r in COURT},disclosure_events=[])
    @property
    def stage(self):return self.stages[self.state['stage_index']]
    @property
    def disclosure_round(self):return self.stage['disclosure_round']
    def issue_session(self,role,issuer):
        require(issuer is self._issuer and role in self._keys,'Only the trusted court issues role capabilities.');return Session(role,self._keys[role])
    def actor(self,s):
        require(isinstance(s,Session) and s.role in self._keys and s.capability is self._keys[s.role],'Use a valid single-role capability.');return s.role
    def _disclose(self,ids,reason):
        new=[d for d in ids if d not in self.state['disclosed']];self.state['disclosed']+=new
        if new:self.state['disclosure_events'].append(dict(stage=self.stage['stage_id'],document_ids=new,roles=sorted(COURT),reason=reason,admission_effect='none'))
    def enter_next_stage(self,issuer):
        require(issuer is self._issuer and self.state['stage_index']+1<len(self.stages),'Only the trusted court advances a nonterminal stage.')
        self.state['stage_index']+=1;self._disclose(self.stage['release_documents'],'scheduled_stage_release');return self.stage['stage_id']
    def _visible(self,role,doc):
        return role in COURT and doc in self.state['disclosed'] and self.docs[doc]['min_round']<=self.disclosure_round and (self.docs[doc]['privacy']!='defense_only' or role=='R_DEFENSE')
    def known_fact_ids(self,role):
        if role not in self.stage['witnesses']:return []
        return [f for f in self.roles[role]['fact_ids'] if role in self.facts[f]['roles'] and any(self._visible('R_JUDGE',d) for d in self.facts[f]['doc_ids'])]
    def fact_view(self,fid):
        f=self.facts[fid]
        return {k:copy.deepcopy(f[k]) for k in ['fact_id','text','source_locators','epistemic_status','source_aliases','qualifications']}
    def role_view(self,session):
        role=self.actor(session);base=dict(role=role,stage=self.stage['stage_id'],round=self.stage['round'],personality=self.roles[role]['personality'])
        if role in COURT:return dict(**base,documents=[dict(doc_id=k,title=d['title']) for k,d in self.docs.items() if self._visible(role,k)],legal_catalog=[dict(legal_id=k,title=r['title']) for k,r in self.laws.items() if r.get('min_disclosure_round',0)<=self.disclosure_round],disclosure_events=copy.deepcopy(self.state['disclosure_events']))
        return dict(**base,knowledge=[self.fact_view(f) for f in self.known_fact_ids(role)],unknowns=[])
    def dispatch(self,session,a):
        role=self.actor(session);require(isinstance(a,dict) and a.keys()<={'action','target'},'Use public access fields.');kind=a.get('action');target=a.get('target')
        require(role in COURT,'This access action requires a court participant.')
        if kind=='read_law':
            require(target in self.laws and self.laws[target].get('min_disclosure_round',0)<=self.disclosure_round,'Unavailable legal source.');row=self.laws[target]
            if target not in self.state['law_read'][role]:self.state['law_read'][role].append(target)
            return {**{k:copy.deepcopy(row[k]) for k in ['legal_id','title','text','effective','effective_basis','effective_precision','law_cutoff','historical_version','application_restrictions','url','publication_date']},'locators':[e['locator'] for e in row['source_excerpts']]}
        require(target in self.docs,'Unavailable document.');d=self.docs[target]
        if kind in {'request_discovery','interview_client','investigate'}:
            require(role in LAWYERS and self.stage['kind']=='preparation' and d['min_round']<=self.disclosure_round,'Request unavailable to this role or phase.')
            if kind=='request_discovery':
                require(d['release']=='discovery','Use the matching source route.');self._disclose([target],'single_valid_counsel_request');return dict(disclosed=[target],audience=sorted(COURT))
            require(role=='R_DEFENSE' and (kind,d['release']) in {('interview_client','client'),('investigate','investigation')},'This private preparation route belongs to defense counsel.')
            require(set(d['requires_read'])<=set(self.state['read'][role]),'Read the currently available prerequisite sources first.')
            if target not in self.state['disclosed']:self.state['disclosed'].append(target)
        else:require(kind=='read_document','Unavailable access action.')
        require(self._visible(role,target),'Document unavailable to this recipient or phase.')
        if target not in self.state['read'][role]:self.state['read'][role].append(target)
        return dict(doc_id=target,text=self.paths[target].read_text(encoding='utf8'),fact_ids=list(d['fact_ids']),reader_role_id=d['reader_role_id'],
            permitted_uses=list(d['permitted_uses']),source_fragments=[dict(fact_id=f,permitted_uses=[] if d['privacy']=='defense_only' else list(self.facts[f]['permitted_uses']),source_aliases=copy.deepcopy(self.facts[f]['source_aliases']),required_fragment_group=copy.deepcopy(self.facts[f].get('required_fragment_group'))) for f in d['fact_ids']],
            evidence_notice='Disclosure, examination, offer, admission, purpose and delivery are separate.')
