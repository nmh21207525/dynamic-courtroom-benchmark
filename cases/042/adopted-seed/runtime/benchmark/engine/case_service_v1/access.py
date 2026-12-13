"""Data-scoped access, using the common opaque capability primitive."""
import copy,hashlib
from pathlib import Path

def _under(path,root):
    try:path.relative_to(root);return True
    except ValueError:return False
from ..case032.access import Session,AccessRejected,LAWYERS,COURT,require,read

class Access:
    def __init__(self,case,issuer):
        self.case=Path(case).resolve();self.world=self.case/'world';self._issuer=issuer
        self.manifest=read(self.world/'manifest.json');self.extension=read(self.case/'source_reference/case_extension.json')
        require(self.manifest['case_id']==self.extension['case_id'],'Case identity mismatch.')
        require(self.extension['adapter_protocol']=='source-case-service-v1','Unsupported source service protocol.')
        self.stages=read(self.world/'procedure.json')
        for s in self.stages:s.update(self.extension['stage_extensions'][s['stage_id']])
        self.docs={r['doc_id']:{**r,**self.extension['document_extensions'][r['doc_id']]} for r in read(self.world/'documents_index.json')}
        self.facts={r['fact_id']:r for r in map(__import__('json').loads,(self.world/'facts.jsonl').read_text(encoding='utf8').splitlines())}
        for k,r in self.facts.items():r.update(self.extension['fact_extensions'][k])
        self.roles={r['role_id']:r for r in (read(p) for p in (self.world/'roles').glob('*.json'))}
        for k,r in self.roles.items():r.update(self.extension['role_extensions'][k])
        self.laws={r['legal_id']:r for r in map(__import__('json').loads,(self.case/'legal_corpus/corpus.jsonl').read_text(encoding='utf8').splitlines())}
        for k,r in self.laws.items():
            r.update(self.extension['law_extensions'][k]);require(r['effective']<=r['law_cutoff']<=self.manifest['law_cutoff'] and hashlib.sha256(r['text'].encode()).hexdigest()==r['text_sha256'],'Invalid source or legal clock.')
        self.paths={k:(self.world/r['path']).resolve() for k,r in self.docs.items()}
        require(all(_under(p,self.world/'documents') and p.is_file() for p in self.paths.values()),'Unsafe source path.')
        self._keys={k:object() for k in self.roles}
        self.state=dict(stage_index=0,disclosed=list(self.manifest['initial_documents']),read={r:[] for r in COURT},law_read={r:[] for r in COURT},disclosure_events=[])
    @property
    def stage(self):return self.stages[self.state['stage_index']]
    def issue_session(self,role,issuer):
        require(issuer is self._issuer and role in self._keys,'Only the trusted service issues capabilities.');return Session(role,self._keys[role])
    def actor(self,s):
        require(isinstance(s,Session) and s.role in self._keys and s.capability is self._keys[s.role],'Invalid single-role capability.');return s.role
    def visible(self,role,d):return role in COURT and d in self.state['disclosed'] and self.docs[d]['min_round']<=self.stage['disclosure_round'] and (self.docs[d]['privacy']!='defense_only' or role=='R_DEFENSE')
    def known_fact_ids(self,role):
        if role not in self.stage['witnesses']:return []
        return [f for f in self.roles[role]['fact_ids'] if role in self.facts[f]['roles'] and any(self.visible('R_JUDGE',d) for d in self.facts[f]['doc_ids'])]
    def fact_view(self,f):return {k:copy.deepcopy(self.facts[f][k]) for k in ['fact_id','text','source_locators','epistemic_status','qualifications']}
    def role_view(self,s):
        role=self.actor(s);v=dict(role=role,stage=self.stage['stage_id'],round=self.stage['round'],personality=self.roles[role]['personality'])
        if role in COURT:
            v.update(documents=[dict(doc_id=k,title=d['title']) for k,d in self.docs.items() if self.visible(role,k)],legal_catalog=[dict(legal_id=k,title=l['title']) for k,l in self.laws.items()],disclosure_events=copy.deepcopy(self.state['disclosure_events']))
        # Witness knowledge is supplied only in a question-specific packet.
        return v
    def dispatch(self,s,a):
        role=self.actor(s);kind=a['action'];target=a.get('target');require(role in COURT,'Court participant required.')
        if kind=='read_law':
            require(target in self.laws,'Unavailable law.');r=self.laws[target]
            if target not in self.state['law_read'][role]:self.state['law_read'][role].append(target)
            return {k:copy.deepcopy(r[k]) for k in ['legal_id','title','text','effective','law_cutoff','effective_basis','historical_version','application_restrictions']}
        require(target in self.docs,'Unavailable material.');d=self.docs[target]
        if kind=='request_discovery':
            route=self.extension['case_rules']['request_routes'].get(target)
            require(route and role in route['actors'],'No authorized request route.')
            order=[r['stage_id'] for r in self.stages];require(order.index(self.stage['stage_id'])>=order.index(route['earliest_stage']),'This request is not yet open.')
            if target not in self.state['disclosed']:
                self.state['disclosed'].append(target);self.state['disclosure_events'].append(dict(stage=self.stage['stage_id'],document_ids=[target],roles=sorted(COURT),reason='single_valid_counsel_request',admission_effect='none'))
            return dict(disclosed=[target],audience=sorted(COURT),admission_effect='none')
        require(kind=='read_document' and self.visible(role,target),'Material unavailable to this recipient or phase.')
        if target not in self.state['read'][role]:self.state['read'][role].append(target)
        return dict(doc_id=target,text=self.paths[target].read_text(encoding='utf8'),fact_ids=d['fact_ids'],admission_effect='none')

def disclosed_selection(packet, chosen):
    """Only complete, actually selected passages can become trial evidence."""
    invited = [fact["fact_id"] for fact in packet["knowledge"]]
    require(isinstance(chosen, list) and all(isinstance(item, str) for item in chosen)
            and len(chosen) == len(set(chosen)) and set(chosen) <= set(invited),
            "The witness selected an unauthorized or duplicate source ID.")
    available = set(chosen)
    for group in packet.get("continuation_groups", []):
        if not set(group) <= available:
            available.difference_update(group)
    return [item for item in invited if item in available]
