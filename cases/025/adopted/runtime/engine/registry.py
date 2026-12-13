"""Trusted common registration, including explicit case adapters and protocols."""
import hashlib,importlib,json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SUPPORTED_ROUNDS=frozenset({2,3,4,5})
FIXED_FOUR_PROTOCOL = 'fixed-four-round-v1'
FIXED_FOUR_TERMINAL = 'reserve_all_count_terminal_order_until_final_stage'

def registry():
    data=json.loads((ROOT/'registry.json').read_text(encoding='utf8'))
    if data.get('schema_version')!='shared-court-registry-1':raise ValueError('invalid_runtime_registry')
    return data['cases']

def registration(case_id):
    records=registry()
    if case_id not in records:raise ValueError('unregistered_case:'+str(case_id))
    row=records[case_id]
    if row['kind'] not in {'source_scoped_v1','reference_fixed_three'}:raise ValueError('unregistered_case_kind')
    if type(row['rounds']) is not int or row['rounds'] not in SUPPORTED_ROUNDS:raise ValueError('unsupported_declared_round_count')
    registered_protocol(row)
    return row

def protocol_for_rounds(rounds):
    if type(rounds) is not int or rounds not in SUPPORTED_ROUNDS:raise ValueError('unsupported_declared_round_count')
    return 'declared-'+{2:'two',3:'three',4:'four',5:'five'}[rounds]+'-round-v1'

def registered_protocol(row):
    default = 'fixed-three-round-v1' if row['kind'] == 'reference_fixed_three' else protocol_for_rounds(row['rounds'])
    declared = row.get('execution_protocol', default)
    if declared == FIXED_FOUR_PROTOCOL:
        if (row['kind'] != 'source_scoped_v1' or type(row['rounds']) is not int or row['rounds'] != 4
                or row.get('terminal_motion_policy') != FIXED_FOUR_TERMINAL):
            raise ValueError('invalid_fixed_four_binding')
        return declared
    if declared != default or row.get('terminal_motion_policy') == FIXED_FOUR_TERMINAL:
        raise ValueError('unrecognized_execution_binding')
    return default

def validate_schedule(stages,rounds):
    protocol_for_rounds(rounds)
    if not isinstance(stages,list) or not stages:raise ValueError('empty_declared_schedule')
    ids=[s['stage_id'] for s in stages]
    if len(set(ids))!=len(ids):raise ValueError('duplicate_stage_id')
    if any(type(s['round']) is not int or s['round']<0 or s['round']>rounds for s in stages):raise ValueError('invalid_stage_round')
    if {s['round'] for s in stages if s['round']>0}!=set(range(1,rounds+1)):raise ValueError('missing_declared_round')
    if stages[-1]['kind']!='jury' or stages[-1]['round']!=rounds:raise ValueError('invalid_declared_terminal_stage')
    for i,stage in enumerate(stages):
        if stage.get('next_stage_id')!=(ids[i+1] if i+1<len(ids) else 'done'):raise ValueError('inconsistent_stage_successor')

def for_world(world):return registration(world.manifest['case_id'])

def expected_protocol(case):
    case=Path(case)
    manifest=case/'world/manifest.json'
    if manifest.is_file():case_id=json.loads(manifest.read_text(encoding='utf8'))['case_id']
    else:
        matches=[key for key,row in registry().items() if case.name in {key,row['folder'],*row['aliases']}]
        if len(matches)!=1:return None
        case_id=matches[0]
    row=registration(case_id)
    return registered_protocol(row)

def handler(row,field):
    name=row[field]
    if not name.startswith('engine.case') or any(x in name for x in ['/', '\\', '..']):
        raise ValueError('invalid_registered_handler')
    module_name,attribute=name.rsplit(':',1)
    module=importlib.import_module(module_name)
    path=Path(module.__file__).resolve()
    if not path.is_relative_to(ROOT/'engine'):raise ValueError('handler_outside_runtime')
    relative=path.relative_to(ROOT).as_posix()
    expected=row['adapter_code_sha256'].get(relative)
    if not expected or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
        raise ValueError('registered_handler_changed:'+relative)
    return getattr(module,attribute)

def verify_adapter(row):
    for rel,expected in row.get('adapter_code_sha256',{}).items():
        path=(ROOT/rel).resolve()
        if not path.is_relative_to(ROOT/'engine') or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
            raise ValueError('registered_adapter_fingerprint_mismatch:'+rel)

def resolve_case(value):
    value=str(value);records=registry();matches=[]
    for case_id,row in records.items():
        if value in {case_id,row['folder'],*row['aliases']}:matches.append((case_id,ROOT/row['folder']))
    if len(matches)>1:raise ValueError('ambiguous_case_registration')
    if matches:case_id,path=matches[0]
    else:
        path=Path(value).resolve()
        manifest=path/'world/manifest.json'
        if not manifest.is_file():raise ValueError('case_not_registered')
        case_id=json.loads(manifest.read_text(encoding='utf8')).get('case_id')
        row=registration(case_id)
        if path.name not in {case_id,row['folder'],*row['aliases']}:raise ValueError('unregistered_case_directory')
    path=path.resolve()
    manifest=path/'world/manifest.json'
    if not manifest.is_file() or json.loads(manifest.read_text(encoding='utf8')).get('case_id')!=case_id:
        raise ValueError('registered_case_identity_mismatch')
    registration(case_id)
    return path
