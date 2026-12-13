"""Install only 033 data and fingerprinted adapter into a pinned shared project."""
import argparse
import hashlib
import json
import os
import shutil
from pathlib import Path


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def install(runtime, case, pin):
    runtime, case = Path(runtime).resolve(), Path(case).resolve()
    resource = Path(__file__).resolve().parent
    if read(case / 'world/manifest.json')['case_id'] != 'CA-PILOT-033' or case.name != 'CA-PILOT-033':
        raise ValueError('Use the actual CA-PILOT-033 input directory.')
    for relative, expected in pin['core_files_verified'].items():
        if sha(runtime / relative) != expected:
            raise ValueError('Shared core pin mismatch: ' + relative)
    adapter = resource / 'engine/case033'
    files = {p.relative_to(resource).as_posix(): sha(p) for p in adapter.rglob('*.py')}
    required = {'engine.py', 'access.py', 'native_scoring.py', 'termination.py', 'policies.py', 'primitives.py'}
    if not required <= {p.name for p in adapter.glob('*.py')}:
        raise ValueError('The case adapter is incomplete.')
    registry = read(runtime / 'registry.json')
    for relative in files:
        target = runtime / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(resource / relative, target)
    # The immutable case remains at its stable canonical path; registration
    # points to it. Normal run_one/World still validates the actual case ID.
    registry['cases']['CA-PILOT-033'] = {
        'kind': 'source_scoped_v1', 'folder': os.path.relpath(case, runtime).replace('\\', '/'),
        'aliases': ['033'], 'rounds': 4, 'extension': 'source_reference/case_extension.json',
        'engine': 'engine.case033.engine:KiddEngine', 'score_item': 'engine.case033.native_scoring:score_item',
        'applicable': 'engine.case033.native_scoring:case_applicable',
        'completion': 'engine.case033.termination:completion_if_terminated',
        'normal_completion': 'engine.case033.termination:normal_completion',
        'terminal_motion_policy': 'four_round_panel_specific_closed_record_completion',
        'procedure_note': 'Complete the four distinct trial blocks in order. A ruling on an earlier indictment ends only that panel. Case-wide court completion requires the actual fourth prosecution closure and a bound ruling disposing of the last live indictment. Earlier receipts and ballots stay with their own panels.',
        'adapter_code_sha256': files}
    (runtime / 'registry.json').write_text(json.dumps(registry, ensure_ascii=True, indent=2) + '\n', encoding='utf-8')
    for relative, expected in pin['core_files_verified'].items():
        if sha(runtime / relative) != expected:
            raise ValueError('Protected shared core changed during installation.')
    return {'status': '033_registered', 'runtime': str(runtime), 'case': str(case), 'rounds': 4,
            'adapter_files': files, 'shared_core_files_unchanged': len(pin['core_files_verified'])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', required=True, type=Path)
    parser.add_argument('--case', required=True, type=Path)
    parser.add_argument('--pin', required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(install(args.runtime, args.case, read(args.pin)), ensure_ascii=True))


if __name__ == '__main__':
    main()
