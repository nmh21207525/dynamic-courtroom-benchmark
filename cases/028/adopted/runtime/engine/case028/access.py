"""Case 028 source access additions on the existing role-capability service."""

import copy
import hashlib
import json
from pathlib import Path

from ..case026.access import AccessController, COURT, read, require


class BannonAccess(AccessController):
    def __init__(self, case, issuer):
        self.case = Path(case).resolve()
        self.world = self.case/'world'
        self._issuer = issuer
        self.manifest = read(self.world/'manifest.json')
        self.extension = read(self.case/'source_reference/case_extension.json')
        require(self.manifest['case_id']==self.extension['case_id']=='CA-PILOT-028', 'Use the registered case.')
        self.stages = read(self.world/'procedure.json')
        for stage in self.stages:
            stage.update(self.extension['stage_extensions'][stage['stage_id']])
        self.docs = {row['doc_id']:dict(row,**self.extension['document_extensions'][row['doc_id']])
                     for row in read(self.world/'documents_index.json')}
        self.facts = {}
        for line in (self.world/'facts.jsonl').read_text(encoding='utf-8').splitlines():
            row = json.loads(line)
            self.facts[row['fact_id']] = dict(row,**self.extension['fact_extensions'][row['fact_id']])
        self.roles = {}
        for path in (self.world/'roles').glob('*.json'):
            row = read(path)
            self.roles[row['role_id']] = dict(row,**self.extension['role_extensions'][row['role_id']])
        self.laws = {}
        for line in (self.case/'legal_corpus/corpus.jsonl').read_text(encoding='utf-8').splitlines():
            row = json.loads(line)
            ident = row['legal_id']
            row.update(self.extension['law_extensions'][ident])
            require(row['effective'] <= row['law_cutoff'] <= self.manifest['law_cutoff']
                    and hashlib.sha256(row['text'].encode('utf-8')).hexdigest()==row['text_sha256'], 'Invalid law clock or text.')
            self.laws[ident] = row
        self.paths = {ident:(self.world/row['path']).resolve() for ident,row in self.docs.items()}
        require(all(p.is_relative_to(self.world/'documents') and p.is_file() for p in self.paths.values()),
                'A source path is unavailable.')
        self._keys = {role:object() for role in self.roles}
        self.state = dict(stage_index=0,disclosed=list(self.manifest['initial_documents']),
                          read={r:[] for r in COURT},law_read={r:[] for r in COURT},disclosure_events=[])

    def visible_law(self, ident):
        return ident in self.laws and self.laws[ident]['min_round'] <= self.stage['round']

    def role_view(self, session):
        view = super().role_view(session)
        if 'legal_catalog' in view:
            view['legal_catalog'] = [row for row in view['legal_catalog'] if self.visible_law(row['legal_id'])]
        return view

    def fact_view(self, ident):
        view = super().fact_view(ident)
        row = self.facts[ident]
        return dict(view, source_aliases=copy.deepcopy(row['source_aliases']), speaker=row['speaker'],
                    charge_ids=copy.deepcopy(row['charge_ids']))

    def dispatch(self, session, action):
        role = self.actor(session)
        kind, target = action['action'], action.get('target')
        if kind == 'read_law':
            require(self.visible_law(target), 'The requested law is unavailable in the current phase.')
        if kind == 'request_discovery':
            route = self.extension['case_rules']['request_routes'].get(target, {})
            require(role in route.get('actors', []), 'This participant has no current request route.')
            stages = [r['stage_id'] for r in self.stages]
            require(self.state['stage_index']>=stages.index(route['earliest_stage']),
                    'This request route has yet to open.')
            require(set(route['requires_read']) <= set(self.state['read'][role]),
                    'Read the listed prerequisite before making the current request.')
            self._disclose([target], 'single_valid_counsel_request')
            return dict(disclosed=[target],audience=sorted(COURT),admission_effect='none')
        result = super().dispatch(session, action)
        if kind == 'read_document':
            doc = self.docs[target]
            result = dict(result, reader_role_id=doc['reader_role_id'], source_kind=doc['source_kind'],
                          permitted_uses=doc['permitted_uses'], original_exhibit=doc['original_exhibit'])
        return result

