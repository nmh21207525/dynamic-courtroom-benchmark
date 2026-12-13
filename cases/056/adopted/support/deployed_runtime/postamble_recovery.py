"""Finalize Fresh8 exports through its frozen registered case verifiers."""
import copy
import hashlib
import json
from pathlib import Path
import time

POLICY='fresh8-native-postamble-repair-v1-20261210'
SEVEN={'050','051','052','054','056','057','058'}


def checked_inputs(run,state,expected_jurors):
    import transport_recovery as recovery
    from engine.world import World
    from engine.journal import Journal
    from engine import output_exports as exports
    run=Path(run).resolve();recovery.prefix(run)
    if state!=recovery.read(run/'state.json'):raise RuntimeError('postamble_state_not_saved')
    world=World(run.parents[1]/'world');journal=Journal(run/'author_events.jsonl')
    if not journal.verify():raise RuntimeError('postamble_journal_invalid')
    completion=world.execution_completion(state,journal.entries)
    if not completion.get('complete'):raise RuntimeError('postamble_hearing_not_complete')
    data=exports._load(run/'jury_record.json')
    cid=run.parents[1].name
    if world.manifest['case_id']!='CA-PILOT-'+cid:raise RuntimeError('postamble_case_mismatch')
    judicial=state.get('flags',{}).get('termination_reason')=='judgment_of_acquittal'
    if cid in SEVEN:
        if expected_jurors!=exports.configured_jurors(world):raise RuntimeError('postamble_juror_roster_changed')
        if not judicial and not exports._complete_panel(data.get('juror_inputs',[]),expected_jurors,data,state):
            raise RuntimeError('postamble_accepted_ballots_mismatch')
    elif cid=='043':
        court=state['case_extension']['court_state'];panels=court['panels']
        if data.get('panel_history')!=panels:raise RuntimeError('postamble_panel_history_mismatch')
        latest=next((p for p in reversed(list(panels.values())) if any(p['receipts'].values())),None)
        inputs=[]
        if latest:
            from engine.case043.mechanics import JURORS
            for role in JURORS:
                receipts=latest['receipts'][role]
                if receipts:inputs.append({'juror':role,'panel_id':latest['panel_id'],'context':receipts[-1]['view'],
                    'receipt_history':receipts,'vote':latest['votes'].get(role)})
        if data.get('juror_inputs')!=inputs:raise RuntimeError('postamble_recipient_history_mismatch')
    else:raise RuntimeError('postamble_outside_fresh8')
    return data,completion,judicial


def install():
    import transport_recovery as recovery
    from engine import output_exports as exports
    original=exports.finalize_jury_record

    def finalize(run,state,*,mock=False,expected_jurors=frozenset()):
        run=Path(run).resolve();flags=state.get('flags',{})
        if (not recovery.scoped(run) or mock or flags.get('injected_backend_fixture')
                or not (flags.get('verdict_done') or flags.get('termination_reason')=='judgment_of_acquittal')):
            return original(run,state,mock=mock,expected_jurors=expected_jurors)
        data,completion,judicial=checked_inputs(run,state,expected_jurors)
        source=run/'jury_record.json';before=source.read_bytes();digest=hashlib.sha256(before).hexdigest()
        history=run/'postamble_history'/(digest+'.json')
        recovery.immutable(history,{'policy':POLICY,'original_jury_record':data,'original_file_sha256':digest})
        updated=copy.deepcopy(data)
        updated.setdefault('protocol','jury-record-1.0');updated.setdefault('juror_inputs',[])
        for key in ('admitted_evidence','arguments','instructions'):updated.setdefault(key,None)
        updated.update(injected_backend_fixture=False,status='not_convened_judgment_of_acquittal' if judicial else 'complete',
            mock=False,verdict=flags.get('verdict'),termination_reason=flags.get('termination_reason'),
            state_stage=state.get('stage'),execution_protocol=state.get('execution_protocol'),
            completed_stages=state.get('completed_stages',[]))
        if flags.get('jury_votes') is not None:updated['votes']=flags['jury_votes']
        else:updated.setdefault('votes',[])
        if updated!=data:exports._save(source,updated)
        proof={'policy':POLICY,'experiment_id':recovery.EXPERIMENT,'freeze_version':recovery.VERSION,
            'case':run.parents[1].name,'run':run.name,'native_completion':completion,
            'state_sha256':hashlib.sha256((run/'state.json').read_bytes()).hexdigest(),
            'events_sha256':hashlib.sha256((run/'author_events.jsonl').read_bytes()).hexdigest(),
            'export_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'model_requests':0,
            'court_rules_and_rubric_changed':False}
        path=run/'postamble_recovery.json'
        if not recovery.immutable(path,proof) and recovery.read(path)!=proof:
            raise RuntimeError('postamble_recovery_proof_changed')
        return source

    exports.finalize_jury_record=finalize
