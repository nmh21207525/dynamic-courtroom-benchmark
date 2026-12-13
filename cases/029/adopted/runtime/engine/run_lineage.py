"""Verify unchanged completed runs reused from a declared frozen execution version."""
import hashlib
import json
from pathlib import Path


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load(path):
    return json.loads(Path(path).read_text())


def verify_run_version(run, version):
    run = Path(run)
    config = load(run / 'run_config.json')
    if config.get('content_fingerprint') == version:
        return {'execution_freeze': version, 'completed_reuse': False}
    provenance = run / 'recovery_provenance'
    record = load(provenance / 'migration.json')
    source = load(provenance / 'source-freeze-manifest.json')
    canonical = json.dumps(source['files'], sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    if (hashlib.sha256(canonical.encode()).hexdigest() != source['version']
            or config.get('content_fingerprint') != source['version']
            or record.get('source_freeze') != source['version']
            or record.get('recovery_freeze') != version
            or record.get('case_id') != run.parent.parent.name
            or record.get('run_name') != run.name
            or record.get('mode') != 'completed_reuse'
            or record.get('source_manifest_sha256') != file_hash(provenance / 'source-freeze-manifest.json')):
        raise RuntimeError('completed_run_lineage_invalid')
    inventory_path = provenance / 'source-files.json'
    if record.get('source_files_sha256') != file_hash(inventory_path):
        raise RuntimeError('completed_run_inventory_changed')
    inventory = load(inventory_path)
    required = {'run_config.json', 'state.json', 'author_events.jsonl', 'summary.json',
                'formal_scores/binding.json', 'formal_scores/grader_gpt.json', 'formal_scores/grader_seed.json'}
    if not required <= set(inventory):
        raise RuntimeError('completed_run_original_records_missing')
    for name, expected in inventory.items():
        relative = Path(name)
        if relative.is_absolute() or '..' in relative.parts or file_hash(run / relative) != expected:
            raise RuntimeError('completed_run_original_record_changed:' + name)
    root = run.parents[3]
    current = load(root / 'freeze/manifest.json')
    case_prefix = 'cases/' + run.parent.parent.name + '/'
    for name, expected in source['files'].items():
        if name.startswith(case_prefix) and '/runs/' not in name:
            if current['files'].get(name) != expected:
                raise RuntimeError('reused_run_case_material_or_rubric_changed:' + name)
    if source['files'].get('config.json') != current['files'].get('config.json'):
        raise RuntimeError('reused_run_model_configuration_changed')
    return {'execution_freeze': source['version'], 'completed_reuse': True,
            'migration_sha256': file_hash(provenance / 'migration.json')}
