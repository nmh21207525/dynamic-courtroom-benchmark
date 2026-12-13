"""Local output exports; never invent juror inputs from the author record."""
from __future__ import annotations
import json
from pathlib import Path

def _load(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}

def _save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(path)

def record_juror_result(run, context, vote):
    """Save the exact context of a successful juror call, including cached calls.

    The caller passes the same context serialized for the model. No complete
    author events, hidden facts or unadmitted documents are loaded here.
    """
    path = Path(run) / 'jury_record.json'
    data = _load(path)
    juror = context['juror']
    entries = {x['juror']: x for x in data.get('juror_inputs', [])}
    entries[juror] = {'juror': juror, 'context': context, 'vote': vote}
    ordered = [entries[k] for k in sorted(entries)]
    common = {k: context[k] for k in ('evidence', 'arguments', 'instructions')}
    same = all((all((x['context'].get(k) == v for k, v in common.items())) for x in ordered))
    data.update({'protocol': 'jury-record-1.0', 'status': 'partial', 'source': 'accepted_juror_model_calls', 'mock': False, 'juror_inputs': ordered, 'votes': [x['vote'] for x in ordered], 'common_inputs_identical': same, 'admitted_evidence': common['evidence'] if same else None, 'arguments': common['arguments'] if same else None, 'instructions': common['instructions'] if same else None, 'note': 'Stored contexts are actual accepted juror inputs or explicitly identified service-view fixtures. Provider request objects, when present, preserve the exact serialized input; no author-only record was substituted.'})
    _save(path, data)

def finalize_jury_record(run, state, *, mock=False):
    """Publish final/paused status without manufacturing unobserved evidence."""
    path = Path(run) / 'jury_record.json'
    data = _load(path)
    flags = state.get('flags', {})
    count = len(data.get('juror_inputs', []))
    if mock or flags.get('injected_backend_fixture'):
        status = 'offline_placeholder'
    elif (state.get('execution_protocol') == 'fixed-four-round-v1' and
          (state.get('case_extension') or {}).get('court_state',{}).get('court_termination')):
        status = 'no_jury_ballot_final_court_order'
    elif flags.get('termination_reason') == 'judgment_of_acquittal':
        status = 'not_convened_judgment_of_acquittal'
    elif flags.get('verdict_done') and count == 6:
        status = 'complete'
    elif flags.get('verdict_done'):
        status = 'input_export_unavailable'
    elif count:
        status = 'partial'
    elif state.get('stage') in ('r3_verdict','r4_verdict'):
        status = 'no_accepted_juror_calls'
    else:
        status = 'not_reached'
    data.setdefault('protocol', 'jury-record-1.0')
    data.setdefault('source', 'no_accepted_juror_model_inputs_saved')
    data.setdefault('juror_inputs', [])
    data.setdefault('admitted_evidence', None)
    data.setdefault('arguments', None)
    data.setdefault('instructions', None)
    data.update({'injected_backend_fixture': bool(flags.get('injected_backend_fixture')), 'status': status, 'mock': bool(mock), 'verdict': flags.get('verdict'), 'termination_reason': flags.get('termination_reason'), 'state_stage': state.get('stage'), 'execution_protocol': state.get('execution_protocol'), 'completed_stages': state.get('completed_stages', [])})
    if flags.get('jury_votes') is not None:
        data['votes'] = flags['jury_votes']
    else:
        data.setdefault('votes', [])
    if not count:
        data['note'] = 'No accepted real juror-model input was saved. Null means unavailable; a complete author record is not a substitute. Mock votes are procedural fixtures.'
    _save(path, data)
    return path
