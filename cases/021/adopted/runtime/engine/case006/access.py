"""Wilson access with explicit unknown-date and primary availability witnesses."""
import hashlib,re
from pathlib import Path
from ..case_service_v1.access import Access as BaseAccess
from ..case032.access import read,require,COURT
class Access(BaseAccess):
    def __init__(self,case,issuer):
        self.case=Path(case).resolve();self.world=self.case/'world';self._issuer=issuer
        self.manifest=read(self.world/'manifest.json');self.extension=read(self.case/'source_reference/case_extension.json')
        require(self.manifest['case_id']==self.extension['case_id']=='CA-PILOT-006' and self.extension['adapter_protocol']=='wilson-source-record-v1','Use the registered Wilson source record.')
        self.stages=read(self.world/'procedure.json')
        for s in self.stages:s.update(self.extension['stage_extensions'][s['stage_id']])
        self.docs={r['doc_id']:{**r,**self.extension['document_extensions'][r['doc_id']]} for r in read(self.world/'documents_index.json')}
        self.facts={r['fact_id']:r for r in map(__import__('json').loads,(self.world/'facts.jsonl').read_text(encoding='utf8').splitlines())}
        for k,r in self.facts.items():r.update(self.extension['fact_extensions'][k])
        self.roles={r['role_id']:r for r in (read(p) for p in (self.world/'roles').glob('*.json'))}
        for k,r in self.roles.items():r.update(self.extension['role_extensions'][k])
        self.laws={r['legal_id']:r for r in map(__import__('json').loads,(self.case/'legal_corpus/corpus.jsonl').read_text(encoding='utf8').splitlines())}
        for k,r in self.laws.items():
            r.update(self.extension['law_extensions'][k]);require(hashlib.sha256(r['text'].encode()).hexdigest()==r['text_sha256'],'Changed law body.')
            require((r.get('access')=='authoring_only' and not r['cutoff_ok'] and self.bound(r)>r['law_cutoff']) or (r.get('access')=='court' and r['cutoff_ok'] and self.bound(r)<=r['law_cutoff']<=self.manifest['law_cutoff']),'Source clock/access classification mismatch.')
        self.paths={k:(self.world/r['path']).resolve() for k,r in self.docs.items()};require(all(p.is_relative_to(self.world/'documents') and p.is_file() for p in self.paths.values()),'Unsafe material path.')
        self._keys={k:object() for k in self.roles};self.state=dict(stage_index=0,disclosed=list(self.manifest['initial_documents']),read={r:[] for r in COURT},law_read={r:[] for r in COURT},disclosure_events=[])
    def bound(self,r):
        if r.get('verified_available_by'):
            require(r.get('source_excerpts') and r['effective']=='unknown','Availability witness must remain distinct from an operative day.');return r['verified_available_by']
        date=r['effective'];require(re.fullmatch(r'\d{4}(?:-\d{2}-\d{2})?',date),'A source clock or explicit availability witness is required.')
        return date+'-12-31' if len(date)==4 else date
    def legal_available(self,r):return r.get('access')=='court' and r['cutoff_ok'] and self.bound(r)<=min(self.manifest['law_cutoff'],self.stage['date'])
    def role_view(self,s):
        v=super().role_view(s)
        if 'legal_catalog' in v:v['legal_catalog']=[x for x in v['legal_catalog'] if self.legal_available(self.laws[x['legal_id']])]
        return v
    def dispatch(self,s,a):
        if a['action']=='read_law':
            require(a.get('target') in self.laws and self.legal_available(self.laws[a['target']]),'Law unavailable at this actual simulated stage date.')
            result=super().dispatch(s,a);r=self.laws[a['target']];result.update(effective_precision=r['effective_precision'],verified_available_by=r.get('verified_available_by'),clock_notice='A reported history year or availability witness is not an invented exact operative day; event-date applicability remains qualified.');return result
        return super().dispatch(s,a)

    def role_fact_view(self,role,fid):
        import copy
        value=self.fact_view(fid)
        override=self.extension['role_fact_overrides'].get(role,{}).get(fid)
        if override:
            for key in ['text','source_locators','qualifications']:value[key]=copy.deepcopy(override[key])
        return value
    def visible(self,role,d):
        if not super().visible(role,d):return False
        if d=='M06':return any(e.get('event')=='stage_release:M06' and e.get('stage')=='r2_examination' and set(e.get('roles',[]))==set(COURT) for e in self.state['disclosure_events'])
        return True
