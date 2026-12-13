import argparse
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shlex
import socket
import subprocess
import sys
import time
import zipfile

HOME = Path(r'/srv/example-user').resolve()
ROOT = Path(r'/srv/example-user/court-old-watch/cases/025').resolve()
CASE = HOME / 'court_hub_fixed4_v4/runtimes/registered/025_Sahlolbei'
RUN = CASE / 'runs/gpt_r1'
AUTH = HOME / 'court-old-watch/AUTHORIZATION.md'
PREFLIGHT = HOME / 'court-old-watch/state/preflight.json'
ORIGINAL = HOME / 'court_finish_024_025_032_v3.zip'
WORK = ROOT / 'work'
RECOVERY = HOME / 'court_auto_four_v1/025/court-recovery'
ERROR = '0720d5f2a4880b3dfe630c8fb6014be83b5eac7db6f2abd698d74adcb767a095'
MARKER = RECOVERY / ('court-attempt-' + ERROR + '-15.json')
PROTECTED = ('gpt_r2', 'seed_r1', 'seed_r2')
PROTOCOL = '025-dec06-streaming-recovery-v1'
HOST = socket.gethostname()


def need(condition, message):
    if not condition:
        raise RuntimeError(message)


def read(path):
    return json.loads(Path(path).read_text())


def sha(path):
    path = Path(path)
    need(path == path.resolve() and path.is_file(), 'missing or redirected source: ' + path.name)
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def stamp(path):
    value = Path(path).stat()
    return [value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns]


def atomic(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name('.' + path.name + '.' + str(os.getpid()) + '.tmp')
    with temporary.open('x') as output:
        json.dump(value, output, ensure_ascii=False, indent=2)
        output.write('\n')
        output.flush()
        os.fsync(output.fileno())
    os.replace(temporary, path)


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def source(home):
    import authority246 as authority
    need(Path(home) == HOME and HOST == 'iZ2ze0kjpuqm9nvsmq93ebZ', 'source host/scope mismatch')
    need(not (WORK / 'disabled.json').exists(), 'private recovery disabled')
    document = read(WORK / 'authority.json')
    need(document['protocol'] == PROTOCOL and document['scope'] == ['025'], 'authority scope mismatch')
    for path, expected in document['source_hashes'].items():
        need(sha(Path(path)) == expected, 'source hash changed: ' + Path(path).name)
    authority._smallproof(read(PREFLIGHT))
    return document


def keys(*args):
    values = {}
    with (HOME / 'court-old-watch/secrets/provider.env').open() as source_file:
        for line in source_file:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if line.startswith('export '):
                line = line[7:]
            key, separator, value = line.partition('=')
            if separator and key in ('PACKY_API_KEY', 'ARK_API_KEY'):
                parsed = shlex.split(value, comments=True)
                need(len(parsed) == 1, 'invalid private credential format')
                values[key] = parsed[0]
    need(set(values) == {'PACKY_API_KEY', 'ARK_API_KEY'}, 'private credential loader incomplete')
    need(values['PACKY_API_KEY'] != values['ARK_API_KEY'], 'provider identities collide')
    return values['PACKY_API_KEY'], values['ARK_API_KEY']


def boundary():
    baseline = read(WORK / 'baseline.json')
    for name in ('summary.json', 'progress.json', 'call_attempts.jsonl', 'model_io.jsonl', 'state.json', 'jury_record.json'):
        path = RUN / name
        need(stamp(path) == baseline['boundary'][name]['stat'], 'native boundary changed: ' + name)
    need(sha(MARKER) == baseline['attempt_marker_sha256'], 'historical attempt marker changed')
    need(sha(RECOVERY / 'last_court_stop.json') == baseline['last_stop_sha256'], 'historical stop receipt changed')
    need(not any((RUN / name).exists() for name in ('state.tmp', '.step-checkpoint', '.checkpoint-building', 'inflight_request.json')), 'stranded native transaction')
    return baseline


def reconcile():
    import pairbridge
    import legacyctl
    paths = [*pairbridge._pairlocks(HOME), CASE / '.launch.lock', CASE / '.run.lock',
             HOME / 'court_auto_four_v1/025/manager.lock', WORK / '025/manager.lock']
    locks = [{'path': str(path), 'held': pairbridge._locked(path, optional=True)} for path in paths]
    processes = []
    pointers = [HOME / 'court_auto_four_v1/025/latest.json', HOME / 'court_246_resume_v1/latest.json', WORK / '025/latest.json']
    for pointer in pointers:
        if not pointer.exists():
            continue
        job = Path(read(pointer)['job'])
        for name in ('owner.json', '025.owner.json'):
            path = job / name
            if not path.exists():
                continue
            owner = read(path)
            pid = owner.get('pid')
            birth = legacyctl.birth(pid) if isinstance(pid, int) else None
            processes.append({'path': str(path), 'pid': pid, 'recorded_birth': owner.get('start_ticks'),
                              'live_birth': birth, 'same_process': bool(birth and birth == owner.get('start_ticks'))})
    return {'time': now(), 'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
            'locks': locks, 'processes': processes, 'busy': any(row['held'] for row in locks) or any(row['same_process'] for row in processes)}


def install_native(native, vendor, case, fence, length=None):
    import stream25
    stream25.install(case)
    import citation25
    citation25.install()


def attach_cache():
    case = CASE
    import engine.llm as llm
    import streamio
    import types
    rt = case.parent
    original = llm.ResponsesBackend.call
    source_text = (rt / 'engine/llm.py').read_text()
    expression = "any(json.loads(line).get('request_hash')==request_hash and 'response' in json.loads(line)\n                           for line in io_path.read_text().splitlines() if line.strip())"
    need(source_text.count(expression) == 1, 'native cache journal implementation changed')
    compiled = compile(source_text.replace(expression, '_recovery25_journal(io_path, request_hash)'), str(rt / 'engine/llm.py'), 'exec')
    code = streamio._callcode(compiled)
    llm._recovery25_journal = lambda path, key: streamio.lookup(case, path, key)
    if getattr(original, '__module__', None) == 'engine.llm':
        llm.ResponsesBackend.call = types.FunctionType(code, vars(llm), original.__name__, original.__defaults__)
    else:
        need(False, 'unexpected native cache wrapper order')


def install():
    import authority246 as authority
    import autoengine
    import case25
    import credentials
    import dispatch246
    import handoff
    import runner246
    import session
    import trifront
    import memlimit

    def resource_base(home):
        need(Path(home) == HOME, 'resource lease scope differs')
        destination = WORK / 'resources'
        destination.mkdir(parents=True, exist_ok=True)
        return destination

    memlimit._base = resource_base

    authority.get_source = source
    authority.check = lambda home, reference: source(home) == reference
    session.keys = keys
    autoengine.keys = keys
    runner246.ask = keys
    def assets(home):
        import legacyctl
        destination = WORK / 'tools'
        destination.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(ROOT / 'launcher.zip') as archive:
            for name, expected in legacyctl.PINS.items():
                raw = archive.read('assets/' + name)
                need(hashlib.sha256(raw).hexdigest() == expected, 'original audit tool hash differs')
                legacyctl.sha_blob(destination / name, raw, expected)
        return destination

    dispatch246.assets = assets
    oldbase = autoengine.base
    autoengine.base = lambda home, case: WORK / '025' if case == '025' else oldbase(home, case)

    def group(home, job):
        path = Path(read(Path(job) / 'origin.json')['group'])
        need(path.parent == WORK / 'launches' and path == path.resolve(), 'private campaign scope mismatch')
        need(read(path / 'scope.json')['cases'] == ['025'], 'private campaign includes another case')
        return path

    autoengine.group = group
    autoengine.NEW = str((WORK).relative_to(HOME))
    handoff.accepted = lambda home, archive, selected, old, reference: selected == ('025',) and reference == source(home)
    oldpreflight = credentials.preflight

    def preflight(home, *, authorized_replacement, before_route=None):
        need(authorized_replacement and callable(before_route) and before_route(), 'preflight not bound to manager')
        reference = source(home)
        receipt = read(PREFLIGHT)
        need(receipt['observed_at'] >= 1796515200, 'four-route preflight predates Dec6 authority')
        if time.time() - receipt['observed_at'] > 3600:
            return oldpreflight(home, authorized_replacement=True, before_route=before_route)
        receipt = dict(receipt, time=now(), reused_source_sha256=reference['source_hashes'][str(PREFLIGHT)])
        return receipt

    credentials.preflight = preflight
    original_install = trifront.install

    def scoped_install(cid, home=None):
        need(cid == '025' and Path(home) == HOME, 'only case 025 is authorized')
        original_install(cid, home)
        sys.path.insert(0, str(CASE.parent))
        import citation25
        citation25.install()
        citation25.install_physical()
        attach_cache()
        prior_stat = case25._stat
        prior_trial = case25._trial
        prior_codec = case25.install_court_codec
        prior_fence = case25.FirstWire
        import worker025base
        prior_load = worker025base._load

        def load_pair(home, asset):
            pair = prior_load(home, asset)
            import stream25
            stream25.bind_pair(pair, CASE)
            return pair

        worker025base._load = load_pair

        class FirstPending(prior_fence):
            def accepts(self, backend, body):
                if not self.passed and Path(backend.ledger.run_dir) == RUN:
                    import physical
                    pending = physical._inflight(RUN)
                    need((pending.get('request_hash'), pending.get('slot'), pending.get('role'), pending.get('attempt')) ==
                         ('5213c5d092146470d69c97d08b94e8c1a4615db9c68957bd48eebe3c94f53993', 'step-15/5', 'R_JUROR_05', 2),
                         'first resumed request differs from the original failed juror slot')
                    self.passed = True
                return super().accepts(backend, body)

        def assess(home, case, out, supervisor, flags):
            row = prior_stat(home, case, out, supervisor, flags)
            current = read(RUN / 'scores/model_subset/grader_gpt.json')
            if citation25.unsent(RUN, 'gpt', current):
                need(set(row['held_cells']) <= {'gpt_r1/gpt'} and dict(flags)['gpt_r1'] == 'completed', 'independent native hold remains')
                row.update(status='ready', eligible=True, held_cells=[], reason='exact application7 rejected by local slot regex before transport; same request recovery only')
                row['grade_plan']['gpt_r1/gpt'].update(state='source_bound_unsent_recovery', dispatch=True)
            if dict(flags)['gpt_r1'] == 'paused':
                baseline = boundary()
                source(home)
                need(not row['held_cells'], 'current native provider hold')
                row['court'].update(status='source_bound_streaming_repair', dispatch=True, bound=True,
                                    recovery_source_sha256=baseline['boundary']['state.json']['sha256'])
                row.update(status='ready', eligible=True, reason='025 original step15 checkpoint; verified cached jurors reused')
            return row

        def codec(native, vendor, case, fence, length=None):
            install_native(native, vendor, case, fence, length)
            prior_codec(native, vendor, case, fence, length)
            citation25.install_runtime_guards()

        def trial(home, case, pair, native, proof, stop):
            baseline = boundary()
            receipt_path = WORK / 'superseding-recovery.json'
            need(not receipt_path.exists(), 'superseding recovery already attempted; inspect actual native receipts')
            receipt = {'protocol': PROTOCOL, 'time': now(), 'supersedes': str(MARKER),
                       'historical_marker_sha256': sha(MARKER), 'source': baseline['boundary'],
                       'authority_sha256': sha(WORK / 'authority.json'), 'stage': 'r4_verdict', 'step': 15,
                       'prior_recovery_issued_no_request': baseline['no_request_after_prior_recovery'],
                       'partial_write': baseline['partial_write'], 'cache_checks': baseline['cache_checks'],
                       'repair': 'stream archived native requests; fsync unique temporary state then atomic replace'}
            atomic(receipt_path, receipt)
            import legacyctl
            original_dump = legacyctl.dump

            def preserve(path, value, *args, **kwargs):
                if Path(path) == MARKER:
                    need(kwargs.get('fresh') is True and sha(MARKER) == baseline['attempt_marker_sha256'], 'historical marker mutation refused')
                    return None
                return original_dump(path, value, *args, **kwargs)

            from unittest.mock import patch
            with patch.object(legacyctl, 'dump', preserve):
                return prior_trial(home, case, pair, native, proof, stop)

        case25._stat = assess
        case25._trial = trial
        case25.install_court_codec = codec
        case25.FirstWire = FirstPending

    trifront.install = scoped_install


def verify():
    import scoped
    import materials
    baseline = read(WORK / 'baseline.json')
    scores = scoped.inspect_case(HOME, '025')
    material = materials.inspect_materials(HOME, '025')
    result = {'case': '025', 'time': now(), 'scores': scores, 'materials': material,
              'protected_files_unchanged_at_deployment': len(baseline['protected_hashes']), 'complete': False}
    if scores.get('complete') and (scores.get('singles'), scores.get('means')) == (8, 4) and material.get('ok') and material.get('formal_complete') == 4:
        changed = [path for path, expected in baseline['protected_hashes'].items() if sha(Path(path)) != expected]
        need(not changed, 'protected completed court/score changed')
        result['protected_files_unchanged'] = len(baseline['protected_hashes'])
        import worker025base
        import case25
        import grade25
        import trifront
        install()
        trifront.install('025', HOME)
        import dispatch246
        pair = worker025base._load(HOME, dispatch246.assets(HOME) / 'repair_026_scores_v1.zip')
        native, case, vendor, detail, attestation = pair.bind_case(CASE.parent, '025', HOME / 'court_hub_fixed4_v4/pair_final_v2')
        native.select_transport('codex_cli')
        vendor.install_025_hook(native, case, detail[0], detail[1])
        import pairbridge
        pairbridge._add_025_score_codec(pair)
        length = pair.private('length')
        length.install_length_guard(native, case, vendor)
        pair.private('budget_policy').install(native, case)
        case25.install_court_codec(native, vendor, case, case25.FirstWire(case, {'status': 'completed'}), length)
        def offline(event, args):
            if event.startswith('socket.') or event in ('subprocess.Popen', 'os.system', 'os.fork', 'os.posix_spawn'):
                raise RuntimeError('formal verification cannot issue requests')
        sys.addaudithook(offline)
        with grade25.installed(pair, case, lambda: False):
            audit = worker025base._audit(HOME, pair, CASE.parent)
        need((audit['completed_singles'], audit['completed_means']) == (8, 4), 'full native source replay is incomplete')
        published = read(HOME / 'court_246_resume_v1/results/025.json')
        for name in ('singles', 'means'):
            need(audit[name] == published[name], 'full replay differs from published ' + name)
        result['full_native_audit'] = audit
        need(all(sha(Path(path)) == expected for path, expected in baseline['protected_hashes'].items()), 'protected source changed during audit')
        target = WORK / 'delivery-025.zip'
        files = {path: 'runtime/025_Sahlolbei/' + path.relative_to(CASE).as_posix()
                 for path in CASE.rglob('*') if path.is_file() and not path.name.endswith('.lock') and '.step-checkpoint' not in path.parts}
        for name in read(CASE / 'freeze.json')['files']:
            if name.startswith(('world/', 'rubric/', 'legal_corpus/', 'source_reference/')):
                continue
            relative = {'runner': 'run_case.py', 'config': 'config.json'}.get(name, name)
            path = CASE.parent / relative
            files[path] = 'runtime/' + relative
        for name in ('README.md', 'requirements.txt', 'setup.sh', 'reporting.py'):
            path = CASE.parent / name
            if path.is_file():
                files[path] = 'runtime/' + name
        for name in ('control.py', 'launcher.zip', 'recovery25.py', 'stream25.py', 'citation25.py', 'alias25.py', 'restore_alias25.py', 'prepare_alias25.py', 'test_alias25.py', 'audit_citations.py', 'diagnose_citations.py', 'test_citation25.py', 'test_recovery25.py', 'README.md'):
            path = ROOT / name
            files[path] = 'recovery/' + name
        for name in ('baseline.json', 'authority.json', 'superseding-recovery.json', 'physical-recovery-proof.json', 'court-commit-proof.json', 'citation-native-audit.json', 'citation-isolation-tests.log', 'alias-native-dry-run.json', 'alias-native-commit.json', 'alias-isolation-result.json', 'isolation-alias-combined-final.log'):
            path = WORK / name
            if path.is_file():
                files[path] = 'recovery/work/' + name
        for path in (WORK / 'citation-repair').rglob('*'):
            if path.is_file():
                files[path] = 'recovery/work/' + path.relative_to(WORK).as_posix()
        entries = [{'path': relative, 'bytes': path.stat().st_size, 'sha256': sha(path), 'source': str(path)}
                   for path, relative in sorted(files.items())]
        atomic(WORK / 'delivery-manifest.json', {'case': '025', 'files': entries, 'scores': scores})
        with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED, allowZip64=True) as output:
            for path, relative in sorted(files.items()):
                output.write(path, relative)
            output.write(WORK / 'delivery-manifest.json', 'delivery-manifest.json')
            output.write(ROOT / 'deployment.json', 'deployment.json')
        with zipfile.ZipFile(target) as archive:
            need(archive.testzip() is None, 'delivery ZIP CRC check failed')
            for entry in entries:
                with archive.open(entry['path']) as source_file:
                    need(hashlib.file_digest(source_file, 'sha256').hexdigest() == entry['sha256'], 'delivery source digest mismatch')
        result.update(complete=True, delivery=str(target), delivery_sha256=sha(target), manifest=str(WORK / 'delivery-manifest.json'))
        atomic(WORK / 'delivery.sha256.json', {'sha256': result['delivery_sha256'], 'zip': str(target), 'manifest_sha256': sha(WORK / 'delivery-manifest.json')})
    atomic(WORK / 'verification.json', result)
    return result, 0 if result['complete'] else 4


def control(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=('inspect', 'resume', 'verify'))
    options = parser.parse_args(argv)
    need(socket.gethostname() == 'iZ2ze0kjpuqm9nvsmq93ebZ', 'incorrect host')
    if options.command == 'verify':
        import pairbridge
        with contextlib.ExitStack() as stack:
            try:
                for path in (*pairbridge._pairlocks(HOME), CASE / '.launch.lock', CASE / '.run.lock'):
                    handle = stack.enter_context(path.open('rb'))
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print(json.dumps({'case': '025', 'complete': False, 'status': 'native_lock_busy'}))
                return 75
            result, code = verify()
        print(json.dumps(result, ensure_ascii=False))
        return code
    if options.command == 'inspect':
        import autoengine
        evidence = reconcile()
        install()
        result = {'case': '025', 'hostname': socket.gethostname(), 'native': {name: read(CASE / 'runs' / name / 'summary.json')['status'] for name in ('gpt_r1', *PROTECTED)},
                  'ownership': evidence, 'controller': autoengine.public(HOME, '025')}
        print(json.dumps(result, ensure_ascii=False))
        return 0
    evidence = reconcile()
    atomic(WORK / 'resume-lock-reconciliation.json', evidence)
    if evidence['busy']:
        print(json.dumps({'case': '025', 'status': 'running_or_locked', 'evidence': str(WORK / 'resume-lock-reconciliation.json')}))
        return 0
    source(HOME)
    if read(RUN / 'summary.json')['status'] == 'completed':
        proof = read(WORK / 'court-commit-proof.json')
        need(proof['stage'] == 'done' and proof['completed_steps'] == 16 and sha(RUN / 'summary.json') == proof['summary_sha256'], 'completed source checkpoint changed')
        need(not (RUN / 'inflight_request.json').exists(), 'unsettled native request')
        import citation25
        need(citation25.authorized(RUN, 'gpt'), 'missing source-bound citation repair authority')
    else:
        boundary()
    command = [sys.executable, '-IBu', str(ROOT / 'launcher.zip'), 'start', '--home', str(HOME), '--case', '025']
    return subprocess.run(command, stdin=subprocess.DEVNULL).returncode


def main():
    need(socket.gethostname() == 'iZ2ze0kjpuqm9nvsmq93ebZ', 'incorrect recovery host')
    install()
    import autoengine
    return autoengine.main()
