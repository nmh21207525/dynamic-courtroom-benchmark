"""Court-controlled document and source-reader views for CA-PILOT-021."""
import copy
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

LAWYERS = frozenset({'R_DEFENSE', 'R_PROSECUTOR'})
COURT = LAWYERS | {'R_JUDGE'}


class AccessRejected(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise AccessRejected(message)


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


@dataclass(frozen=True)
class Session:
    role: str
    capability: object


class AccessController:
    def __init__(self, case, issuer):
        self._issuer = issuer
        self.case = Path(case).resolve()
        self.world = self.case / 'world'
        self.manifest = read(self.world / 'manifest.json')
        self.extension = read(self.case / 'source_reference/case_extension.json')
        self.manifest.update({k:v for k,v in self.extension['source_manifest'].items() if k not in self.manifest})
        require(self.manifest['case_id'] == 'CA-PILOT-021', 'This access service requires CA-PILOT-021.')
        self.stages = read(self.world / 'procedure.json')
        for stage in self.stages:
            stage['kind'] = self.extension['stage_extensions'][stage['stage_id']]['controller_kind']
        self.docs = {d['doc_id']: d for d in read(self.world / 'documents_index.json')}
        self.facts = {f['fact_id']: f for f in map(json.loads, (self.world / 'facts.jsonl').read_text(encoding='utf8').splitlines())}
        self.roles = {r['role_id']: r for r in (read(p) for p in (self.world / 'roles').glob('*.json'))}
        for ident, doc in self.docs.items(): doc.update(self.extension['document_extensions'][ident])
        for ident, role in self.roles.items(): role.update(self.extension['role_extensions'][ident])
        for ident, fact in self.facts.items(): fact.update(self.extension['fact_extensions'][ident])
        corpus = self.case / 'legal_corpus' / 'corpus.jsonl'
        laws = [json.loads(line) for line in corpus.read_text(encoding='utf8').splitlines()]
        for law in laws: law.update(self.extension['law_extensions'][law['legal_id']])
        self.laws = {law['legal_id']: law for law in laws}
        require(len(laws) == len(self.laws) and all(
            law['effective'] <= law['law_cutoff'] <= self.manifest['law_cutoff'] and
            hashlib.sha256(law['text'].encode()).hexdigest() == law['text_sha256'] for law in laws),
            'Invalid historical law index.')
        self._keys = {role: object() for role in self.roles}
        self.paths = {}
        for doc_id, doc in self.docs.items():
            path = (self.world / doc['path']).resolve()
            require(path.is_relative_to(self.world / 'documents') and path.is_file(), 'Invalid document path.')
            self.paths[doc_id] = path
        self.state = dict(stage_index=0, disclosed=list(self.manifest['initial_documents']),
                          read={role: [] for role in sorted(COURT)},
                          law_read={role: [] for role in sorted(COURT)}, disclosure_events=[])

    @property
    def stage(self):
        return self.stages[self.state['stage_index']]

    def issue_session(self, role, issuer):
        require(issuer is self._issuer and role in self._keys, 'Only the court service issues registered sessions.')
        return Session(role, self._keys[role])

    def actor(self, session):
        require(isinstance(session, Session) and isinstance(session.role, str) and
                session.role in self._keys and self._keys[session.role] is session.capability,
                'A valid role-bound session is required.')
        return session.role

    def enter_next_stage(self, issuer):
        require(issuer is self._issuer and self.state['stage_index'] + 1 < len(self.stages),
                'Only the court service advances to the next registered stage.')
        self.state['stage_index'] += 1
        self._disclose(self.stage['release_documents'], 'scheduled_stage_release')
        return self.stage['stage_id']

    def _disclose(self, ids, reason):
        new = [d for d in ids if d not in self.state['disclosed']]
        self.state['disclosed'].extend(new)
        if new:
            self.state['disclosure_events'].append(dict(
                stage=self.stage['stage_id'], document_ids=new, roles=sorted(COURT),
                reason=reason, admission_effect='none'))

    @property
    def disclosure_round(self):
        return self.stage.get('disclosure_round', self.stage['round'] + (self.stage['kind'] == 'interval'))

    def _visible(self, role, doc_id):
        if doc_id not in self.state['disclosed'] or role not in COURT:
            return False
        doc = self.docs[doc_id]
        return (doc['min_round'] <= self.disclosure_round and
                (doc['privacy'] != 'defense_only' or role == 'R_DEFENSE'))

    def _read_document(self, role, doc_id):
        require(self._visible(role, doc_id), 'This document is unavailable to this role at this stage.')
        if doc_id not in self.state['read'][role]:
            self.state['read'][role].append(doc_id)
        doc = self.docs[doc_id]
        return dict(doc_id=doc_id, text=self.paths[doc_id].read_text(encoding='utf8'), fact_ids=doc['fact_ids'],
                    evidence_notice='Disclosure alone has no effect on admission.')

    def known_fact_ids(self, role):
        if role not in self.stage['witnesses']:
            return []
        card = self.roles[role]
        return [i for i in card['fact_ids'] + card['conditional_fact_ids']
                if role in self.facts[i]['roles'] and
                all(self._visible('R_JUDGE', doc) for doc in self.facts[i]['doc_ids'])]

    def role_view(self, session):
        role = self.actor(session)
        card = self.roles[role]
        view = dict(role=role, stage=self.stage['stage_id'], round=self.stage['round'], personality=card['personality'])
        if role in COURT:
            return {**view, 'documents': [dict(doc_id=i, title=d['title']) for i, d in self.docs.items() if self._visible(role, i)],
                    'legal_catalog': [dict(legal_id=i, title=law['title']) for i, law in self.laws.items()],
                    'disclosure_events': copy.deepcopy(self.state['disclosure_events'])}
        knowledge = [{k: copy.deepcopy(self.facts[i][k]) for k in ('fact_id', 'text', 'source_locators', 'epistemic_status')}
                     for i in self.known_fact_ids(role)]
        return {**view, 'knowledge': knowledge, 'unknowns': (list(card['unknowns']) + list(dict.fromkeys(r['text'] for r in card.get('conditional_unknowns', []) if r['fact_id'] in {f['fact_id'] for f in knowledge}))) if knowledge else []}

    def dispatch(self, session, action):
        role = self.actor(session)
        require(isinstance(action, dict) and action.keys() <= {'action', 'target'},
                'Use the authorized action and document identifier fields.')
        kind = action.get('action')
        target = action.get('target')
        if kind == 'read_law':
            require(role in COURT and isinstance(target, str) and target in self.laws,
                    'This legal excerpt is unavailable to this role.')
            law = self.laws[target]
            if target not in self.state['law_read'][role]:
                self.state['law_read'][role].append(target)
            return {**{k: copy.deepcopy(law[k]) for k in ('legal_id', 'title', 'text', 'effective', 'application_restrictions')},
                    'locators': [span['locator'] for span in law['source_excerpts']]}
        require(isinstance(target, str) and target in self.docs, 'This document is unavailable to this role at this stage.')
        if kind == 'read_document':
            return self._read_document(role, target)
        require(role in LAWYERS and self.stage['kind'] in {'preparation','interval'},
                'Requests are available to counsel during preparation.')
        doc = self.docs[target]
        require(doc['min_round'] <= self.disclosure_round and (doc['privacy'] != 'defense_only' or role == 'R_DEFENSE'), 'This document is unavailable to this role at this stage.')
        route = doc['release']
        if kind == 'request_discovery':
            require(route == 'discovery', 'This document is unavailable to this role at this stage.')
            self._disclose([target], 'valid_counsel_request')
            return dict(disclosed=[target], audience=sorted(COURT))
        require(role == 'R_DEFENSE', 'This private preparation route is available to defense counsel.')
        require((kind, route) in {('interview_client', 'client'), ('investigate', 'investigation')},
                'This document is unavailable to this role at this stage.')
        require(set(doc['requires_read']) <= set(self.state['read'][role]),
                'Read the required source materials before requesting this comparison.')
        if target not in self.state['disclosed']:
            self.state['disclosed'].append(target)
        return self._read_document(role, target)
