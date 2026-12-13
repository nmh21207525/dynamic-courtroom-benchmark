import copy
import gzip
import hashlib
import json
from pathlib import Path

ROOT = Path(r'/srv/example-user/court-old-watch/cases/025').resolve()
BASE = ROOT / 'work/citation-repair/gpt'
VERSION = '025-exact-source-event-alias-v1'


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def need(condition, message):
    if not condition:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def mapping(data, reply, allowed):
    index = {}
    for event in data['record']:
        source = event.get('meta', {}).get('source_event')
        if isinstance(source, str):
            index.setdefault(source, []).append(event['event_id'])
    aliases = {}
    for row in reply['items']:
        for reference in row['evidence']:
            if reference in allowed:
                continue
            targets = index.get(reference, [])
            need(len(targets) == 1 and targets[0] in allowed, 'source event alias missing or ambiguous: ' + reference)
            aliases[reference] = targets[0]
    return aliases


def normalize(reply, allowed, run, name):
    proof_path = BASE / 'alias-proof.json'
    if not proof_path.exists():
        return reply
    need(name == 'gpt' and run.name == 'gpt_r1' and run.parent.parent.name == '025_Sahlolbei', 'source alias scope changed')
    proof = json.loads(proof_path.read_text())
    raw = (BASE / 'alias-before.json').read_bytes()
    snapshot = json.loads(raw)
    need(proof['protocol'] == VERSION and digest(raw) == proof['snapshot_sha256'], 'source alias snapshot changed')
    need(snapshot['attempts'][-1]['number'] == 7 and snapshot['attempts'][-1]['state'] == 'returned' and reply == snapshot['attempts'][-1]['reply'], 'source alias reply changed')
    archive = Path(proof['source_archive'])
    with archive.open('rb') as source:
        need(hashlib.file_digest(source, 'sha256').hexdigest() == proof['source_archive_sha256'], 'source alias archive changed')
    with gzip.open(archive, 'rb') as source:
        source_raw = source.read()
    need(digest(source_raw) == snapshot['attempts'][-1]['prompt_sha256'], 'source alias logical prompt changed')
    from scoring.packing import expand_payload
    data = expand_payload(json.loads(source_raw))
    aliases = mapping(data, reply, allowed)
    need(aliases == proof['aliases'], 'source alias mapping differs from exact original metadata')
    result = copy.deepcopy(reply)
    for row in result['items']:
        row['evidence'] = [aliases.get(reference, reference) for reference in row['evidence']]
    return result
