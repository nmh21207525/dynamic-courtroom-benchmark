import gzip
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'launcher.zip'))
import recovery25 as recovery
import alias25


def main():
    sys.path.insert(0, str(recovery.CASE.parent))
    from scoring.packing import expand_payload
    from scoring import four_model as fm
    folder = recovery.RUN / 'scores/model_subset/gpt'
    raw = (folder.parent / 'grader_gpt.json').read_bytes()
    saved = json.loads(raw)
    recovery.need(len(saved['attempts']) == 7 and saved['attempts'][-1]['state'] == 'returned', 'expected cached application 7')
    request_hash = '4a32ffe0e91d0ff797f2e3a493d50303bea56c35ef416e4f375330aeac938f80'
    cache = recovery.read(folder / 'call_cache' / (request_hash + '.json'))
    recovery.need(cache['record']['ok'] and json.loads(cache['response']['text']) == saved['attempts'][-1]['reply'], 'alias reply lacks successful physical cache')
    archive = folder / 'input_recovery_v1' / (request_hash + '.source.json.gz')
    with gzip.open(archive, 'rb') as source:
        source_raw = source.read()
    recovery.need(alias25.digest(source_raw) == saved['attempts'][-1]['prompt_sha256'], 'alias source prompt differs')
    data = expand_payload(json.loads(source_raw))
    artifact = {row['path'] for row in data['artifacts']}
    allowed = {row['event_id'] for row in data['record']} | artifact
    for values in data['verification_only'].values():
        allowed.update(values)
    behavior = {row['event_id'] for row in data['record'] if row['actor'] == 'R_DEFENSE' and row['kind'] not in {'stage_entered', 'stage_budget_reached', 'run_stopped'}} | artifact
    aliases = alias25.mapping(data, saved['attempts'][-1]['reply'], allowed)
    proof = {'protocol': alias25.VERSION, 'time': recovery.now(), 'snapshot_sha256': alias25.digest(raw), 'source_archive': str(archive), 'source_archive_sha256': recovery.sha(archive), 'aliases': aliases, 'physical_request_hash': request_hash, 'cache_sha256': recovery.sha(folder / 'call_cache' / (request_hash + '.json')), 'rule': 'Exact unique equality join of response evidence reference with original record.meta.source_event; replace with that same record.event_id. No numeric prefix guessing, point or reason changes, or model requests.'}
    for name, content in (('alias-before.json', raw), ('alias-proof.json', json.dumps(proof, ensure_ascii=False, indent=2).encode())):
        target = alias25.BASE / name
        recovery.need(not target.exists(), 'alias evidence already exists; adopt without overwriting')
        with target.open('xb') as output:
            output.write(content)
    normalized = alias25.normalize(saved['attempts'][-1]['reply'], allowed, recovery.RUN, 'gpt')
    accepted, issues = fm._checked(normalized, saved['pending_items'], behavior, allowed)
    recovery.need(not issues and set(accepted) == set(saved['pending_items']), 'normalized source identifiers fail original validator')
    recovery.atomic(recovery.WORK / 'alias-isolation-result.json', {'passed': True, 'network_calls': 0, 'native_writes': 0, 'mapped_source_ids': len(aliases), 'validated_pending_items': list(accepted), 'raw_cache_unchanged': True, 'assessments_unchanged': True})
    print(json.dumps({'passed': True, 'source_id_aliases': aliases, 'native_validator_accepted_items': list(accepted)}))


if __name__ == '__main__':
    main()
