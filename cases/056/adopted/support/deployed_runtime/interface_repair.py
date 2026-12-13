"""Visible action contracts, with exact replay of all legacy model calls."""
import copy
import hashlib
import json
from pathlib import Path

POLICY = 'fresh8-visible-action-contract-v1-20261211'
ROOT = None


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def transform(context, schema, required_artifacts=None):
    """Use only already visible targets; never open a source or change a ruling."""
    context, schema = copy.deepcopy(context), copy.deepcopy(schema)
    changes = []
    if isinstance(context.get('view'), dict) and 'allowed_actions' in context['view']:
        view = context['view']
        allowed = list(view['allowed_actions'])
        legal = {}
        unavailable = {}
        targets = []
        for area in ('arguments', 'offers', 'examinations'):
            targets.extend(k for k, row in view.get(area, {}).items()
                           if row.get('actor') != 'R_DEFENSE' and row.get('stage') == view.get('stage'))
        legal['object'] = targets
        if 'object' in allowed and not targets:
            allowed.remove('object')
            unavailable['object'] = 'No opposing argument, offer or examination exists in this current stage. Continue with another listed action or yield_turn.'
            changes.append('hide_object_without_current_opposing_target')
        names = list(required_artifacts or []) if 'write_artifact' in allowed else []
        legal['write_artifact'] = names
        view['allowed_artifact_filenames'] = names
        if 'write_artifact' in allowed and not names:
            allowed.remove('write_artifact')
            unavailable['write_artifact'] = 'No writable private document is configured for this case/stage. No document submission is required by this empty manifest list.'
            changes.append('hide_write_artifact_with_no_configured_filename')
        elif names:
            changes.append('show_exact_manifest_artifact_filenames')
        view['allowed_actions'] = allowed
        view['legal_action_targets'] = legal
        view['unavailable_actions'] = unavailable
        contracts = context.get('public_action_contract', {}).get('parameters_by_action', {})
        for name in list(contracts):
            if name != 'yield_turn' and name not in allowed:
                del contracts[name]
        if names and 'write_artifact' in contracts:
            contracts['write_artifact']['target'] = 'One exact filename from view.allowed_artifact_filenames: ' + ', '.join(names)
        for name in list(view.get('public_action_contracts', {})):
            if name not in allowed:
                del view['public_action_contracts'][name]
        if 'action' in schema.get('properties', {}):
            schema['properties']['action']['enum'] = [x for x in schema['properties']['action'].get('enum', [])
                                                        if x in allowed or x == 'yield_turn']
    elif 'record_query_contract' in context and 'action' in schema.get('properties', {}):
        # current_evidence is the already authorized exact-text index prepared
        # by the frozen bounded-record service, not the document inventory.
        catalog = context.get('current_evidence')
        if catalog is None:
            closure = context.get('bound_evidence_closure', context.get('bound_prosecution_closure', {}))
            catalog = closure.get('evidence', [])
        if not catalog:
            context['record_query_contract']['actions'] = ['respond']
            context['record_query_contract']['unavailable_actions'] = {'retrieve': 'The current authorized evidence index is empty. Do not invent IDs. Respond from the existing permitted packet, preserving allegations and unknowns as such.'}
            schema['properties']['action']['enum'] = ['respond']
            changes.append('empty_authorized_record_has_respond_path_only')
    elif 'action_schema' in context and isinstance(context.get('stage'), dict):
        allowed = list(schema.get('properties', {}).get('action', {}).get('enum', []))
        unavailable = {}
        if context['stage'].get('kind') != 'examination' and 'examine' in allowed:
            allowed.remove('examine')
            unavailable['examine'] = 'Source examination is available only at an examination stage. Listed source readers are an inventory, not permission to examine now.'
            changes.append('hide_043_examine_outside_examination_stage')
        targets = [x.get('argument_id') for x in context.get('arguments', []) if x.get('actor') != 'R_DEFENSE']
        targets += [x.get('offer_id') for x in context.get('offers', []) if x.get('actor') != 'R_DEFENSE']
        if context.get('submission_window'):
            targets.append(context['submission_window'].get('target_id'))
        if 'object' in allowed and not any(targets):
            allowed.remove('object')
            unavailable['object'] = 'No opposing submission in the current continuing panel is visible as an objection target.'
            changes.append('hide_043_object_without_visible_target')
        schema['properties']['action']['enum'] = allowed
        context['action_schema'] = copy.deepcopy(schema)
        context['allowed_actions'] = allowed
        context['unavailable_actions'] = unavailable
    else:
        return context, schema, []
    context['runtime_interface_revision'] = {'policy': POLICY, 'visible_changes': changes,
        'source_disclosure': 'unchanged; only existing authorized packet and manifest names are used'}
    return context, schema, changes


def prepare(backend, context, schema, required_artifacts=None):
    """Never change an accepted or in-progress legacy request at this slot."""
    if backend is None or not hasattr(backend, 'ledger') or ROOT is None:
        return context, schema, False
    ledger = backend.ledger
    run = Path(ledger.run_dir)
    if not run.is_relative_to(ROOT/'cases'):
        raise RuntimeError('interface_repair_wrong_run_scope')
    slot = f'{ledger.context}/{ledger.ordinal + 1}'
    plan = run/'runtime_interface_plans'/(hashlib.sha256(slot.encode()).hexdigest()+'.json')
    original_hash = digest({'context': context, 'schema': schema})
    if not plan.exists():
        # Early accepted requests predate dispatch_attempts.jsonl. Their original
        # call/usage records are equally binding and must retain the old packet.
        for filename in ('call_attempts.jsonl', 'dispatch_attempts.jsonl', 'usage_ledger.jsonl', 'quality_usage_ledger.jsonl'):
            history = run/filename
            if history.exists():
                with history.open() as stream:
                    for line in stream:
                        if line.strip() and json.loads(line).get('slot') == slot:
                            return context, schema, False
    revised, revised_schema, changes = transform(context, schema, required_artifacts)
    if 'runtime_interface_revision' not in revised:
        return context, schema, False
    revised_hash = digest({'context': revised, 'schema': revised_schema})
    from engine import llm
    record = {'policy': POLICY, 'event_id': 'INTERFACE-'+hashlib.sha256(slot.encode()).hexdigest()[:20],
        'slot': slot, 'original_packet_sha256': original_hash, 'revised_packet_sha256': revised_hash,
        'changes': changes, 'rubric_changed': False, 'hidden_sources_added': False}
    if plan.exists():
        if json.loads(plan.read_text()) != record:
            raise RuntimeError('interface_repair_replay_packet_mismatch')
    else:
        llm.atomic(plan, record)
        llm.append(run/'runtime_interface_events.jsonl', record)
    return revised, revised_schema, True


def install(root):
    global ROOT
    ROOT = Path(root)
    from engine.case_service_v1 import trial, court
    if not getattr(trial.Trial.ask, '_fresh8_interface_revision', False):
        original_ask = trial.Trial.ask

        def ask(self, role, tag, context, schema, fixture, feedback=None):
            if role == 'R_DEFENSE' and not self.owner.mock:
                context, schema, changed = prepare(self.owner.defense, context, schema,
                    self.c.manifest.get('required_artifacts', []))
                self.c._fresh8_visible_contract = changed
            return original_ask(self, role, tag, context, schema, fixture, feedback)

        ask._fresh8_interface_revision = True
        trial.Trial.ask = ask
        original_act = court.Court._act

        def act(self, session, role, kind, target, action):
            if role == 'R_DEFENSE' and kind == 'write_artifact' and getattr(self, '_fresh8_visible_contract', False):
                names = self.manifest.get('required_artifacts', [])
                if target not in names:
                    from engine.case_service_v1.access import require
                    require(False, 'Invalid private artifact filename. Allowed filenames: ' + (', '.join(names) if names else '(none for this case/stage)'))
            return original_act(self, session, role, kind, target, action)

        court.Court._act = act
    from engine.case043 import engine, records
    if not getattr(engine.ExchangeEngine.ask, '_fresh8_interface_revision', False):
        original_043_ask = engine.ExchangeEngine.ask

        def ask043(self, role, tag, payload, schema, fixture):
            if role == 'R_DEFENSE' and not self.mock:
                payload, schema, _ = prepare(self.defense, payload, schema)
            return original_043_ask(self, role, tag, payload, schema, fixture)

        ask043._fresh8_interface_revision = True
        engine.ExchangeEngine.ask = ask043
        original_callback = records.BoundedRecordReview.record_callback

        def callback(self, role, tag, payload, schema, fixture, private=True):
            if not self.mock:
                backend = self.judge if role == 'R_JUDGE' else self.env
                payload, schema, _ = prepare(backend, payload, schema)
            return original_callback(self, role, tag, payload, schema, fixture, private)

        records.BoundedRecordReview.record_callback = callback
        import record_query_feedback
        records.BoundedRecordReview.review_record_call = record_query_feedback.proposed_function(records)[0]
