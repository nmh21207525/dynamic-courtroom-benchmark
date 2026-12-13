"""Capability-bound views; trusted aggregate World data is never serialized."""
from __future__ import annotations

import copy


class AccessDenied(ValueError):
    """Uniform refusal with no private, future or foreign metadata."""


def deny():
    raise AccessDenied('That source is unavailable in this role and stage.')


def current_round(world, state):
    stage = world.stage_by_id.get(state.get('stage'))
    if not stage or state.get('flags', {}).get('court_terminated'):
        deny()
    return stage['round']


def available_document(world, state, doc_id):
    round_ = current_round(world, state)
    doc = world.docs.get(doc_id)
    if not doc or doc_id not in state.get('disclosed', []) or doc['min_round'] > round_:
        deny()
    return doc


def read_document(world, state, doc_id, actor):
    if actor not in {'R_DEFENSE', 'R_PROSECUTOR', 'R_JUDGE'}:
        deny()
    doc = available_document(world, state, doc_id)
    return {'doc_id': doc_id, 'title': doc['title'], 'text': doc['text'],
            'notice': doc['notice'], 'fact_ids': list(doc['fact_ids'])}


def law_result(world, state, legal_id):
    round_ = current_round(world, state)
    law = world.laws.get(legal_id)
    release = world.case_extension['legal_release_round'].get(legal_id)
    if not law or release is None or release > round_:
        deny()
    # Source URL, raw hashes, original captions, snapshot paths, hidden maps and
    # original unit names are audit provenance, not model-facing lookup metadata.
    return {'legal_id': legal_id, 'title': law['title'], 'text': law['text'],
            'notice': 'Attributed reported historical rule or printed instrument. Questions, party claims and historical factual summaries are not automatically current findings.'}


def _source_group(world, fid, role_id):
    matches = [g for g in world.case_extension['qualification_groups'] if fid in g['fact_ids'] and g['role_id'] == role_id]
    if len(matches) != 1:
        deny()
    return matches[0]


def reader_input(world, state, role_id, question, requested_fact_ids):
    round_ = current_round(world, state)
    role = world.roles.get(role_id)
    if not role or role_id in {'R_DEFENSE', 'R_PROSECUTOR', 'R_JUDGE'} or role_id.startswith('R_JUROR'):
        deny()
    if not isinstance(question, str) or not question.strip() or not isinstance(requested_fact_ids, list) or not requested_fact_ids:
        deny()
    selected_groups = []
    for fid in requested_fact_ids:
        fact = world.facts.get(fid)
        if not fact or role_id not in fact['roles'] or fact['min_round'] > round_:
            deny()
        group = _source_group(world, fid, role_id)
        if group not in selected_groups:
            selected_groups.append(group)
    # Canonical group ordering is trusted metadata, never caller order. Preserve
    # the canonical continuation inside every selected own-speaker group.
    ranks = {g['group_id']: i for i, g in enumerate(world.case_extension['qualification_groups'])}
    selected_groups.sort(key=lambda g: ranks[g['group_id']])
    fact_ids = []
    for group in selected_groups:
        for fid in group['fact_ids']:
            fact = world.facts[fid]
            if role_id not in fact['roles'] or fact['min_round'] > round_:
                deny()
            for doc_id in fact['doc_ids']:
                available_document(world, state, doc_id)
            if fid not in fact_ids:
                fact_ids.append(fid)
    return {'role_id': role_id, 'display_name': role['display_name'], 'question': question.strip(),
            'scope': {'stage_id': state['stage'], 'round': round_,
                      'panel_id': world.case_extension['blocks'].get(str(round_), {}).get('panel_id')},
            'rules': 'Select relevant allowed excerpt IDs only. Do not invent testimony, paraphrase additional memories, identify the underlying case, or adopt an attributed prompt as truth. The service returns exact stored text with complete own qualifications.',
            'allowed_excerpt_ids': fact_ids,
            'excerpts': [{'fact_id': fid, 'text': world.facts[fid]['text'],
                          'source_locators': list(world.facts[fid]['source_locators'])} for fid in fact_ids]}


def reader_return(world, state, payload, reply):
    """A model chooses identifiers; trusted service returns immutable text.

    A selected answer expands the complete canonical own-speaker qualification
    group. Reversing, duplicating or omitting returned IDs cannot strip a qualifier.
    """
    round_ = current_round(world, state)
    scope = {'stage_id': state['stage'], 'round': round_,
             'panel_id': world.case_extension['blocks'].get(str(round_), {}).get('panel_id')}
    if payload.get('scope') != scope:
        deny()
    if not isinstance(reply, dict) or set(reply) != {'excerpt_ids'} or not isinstance(reply['excerpt_ids'], list):
        deny()
    returned = reply['excerpt_ids']
    if any(not isinstance(fid, str) or fid not in payload['allowed_excerpt_ids'] for fid in returned):
        deny()
    if not returned:
        return {'role_id': payload['role_id'], 'fact_ids': [], 'excerpts': [],
                'notice': 'No additional reported answer is supplied for that question.'}
    # Recheck against authoritative current access instead of trusting a stale
    # or externally modified callback payload.
    current = reader_input(world, state, payload['role_id'], payload['question'], returned)
    if not set(current['allowed_excerpt_ids']) <= set(payload['allowed_excerpt_ids']):
        deny()
    return {'role_id': payload['role_id'], 'fact_ids': list(current['allowed_excerpt_ids']),
            'excerpts': copy.deepcopy(current['excerpts']),
            'notice': 'Exact stored reported statements and attributed context; no new historical recollection.'}
