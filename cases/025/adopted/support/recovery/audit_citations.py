import json
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'launcher.zip'))
sys.path.insert(0, str(ROOT))
import recovery25 as recovery


def compare_published(result, previous):
    import citation25
    rebound = []
    recovery.need(len(result['singles']) == len(previous['singles']), 'native score inventory changed')
    for current, published in zip(result['singles'], previous['singles']):
        expected = dict(published)
        if current.get('summary_sha256') != published.get('summary_sha256'):
            recovery.need((current['lawyer'], current['repeat']) == ('gpt', 1), 'protected court provenance changed')
            snapshot = recovery.read(recovery.RUN / 'scores/model_subset/grader_gpt.json')
            recovery.need(citation25.unsent(recovery.RUN, 'gpt', snapshot), 'summary provenance change lacks exact unsent failure')
            digest = recovery.sha(recovery.RUN / 'scores/summary.json')
            recovery.need(current['summary_sha256'] == digest, 'replayed summary digest does not match native source')
            expected['summary_sha256'] = digest
            rebound.append({'grader': current['grader'], 'previous': published['summary_sha256'], 'current': digest})
        recovery.need(current == expected, 'citation adapter changed existing source replay: single score')
    recovery.need(result['means'] == previous['means'], 'citation adapter changed existing source replay: means')
    return rebound


def main():
    def offline(event, args):
        if event.startswith('socket.') or event in ('subprocess.Popen', 'os.system', 'os.fork', 'os.posix_spawn'):
            raise RuntimeError('citation audit is offline')
    sys.addaudithook(offline)
    recovery.install()
    import trifront
    import worker025base
    import dispatch246
    import pairbridge
    import case25
    import grade25
    trifront.install('025', recovery.HOME)
    pair = worker025base._load(recovery.HOME, dispatch246.assets(recovery.HOME) / 'repair_026_scores_v1.zip')
    native, case, vendor, detail, attestation = pair.bind_case(recovery.CASE.parent, '025', recovery.HOME / 'court_hub_fixed4_v4/pair_final_v2')
    native.select_transport('codex_cli')
    vendor.install_025_hook(native, case, detail[0], detail[1])
    pairbridge._add_025_score_codec(pair)
    length = pair.private('length')
    length.install_length_guard(native, case, vendor)
    pair.private('budget_policy').install(native, case)
    case25.install_court_codec(native, vendor, case, case25.FirstWire(case, {'status': 'completed'}), length)
    import citation25
    citation25.install()
    from scoring import four_model as fm
    with grade25.installed(pair, case, lambda: False), patch.object(fm, 'save', side_effect=RuntimeError('offline native write')):
        result = worker025base._audit(recovery.HOME, pair, recovery.CASE.parent)
    previous = recovery.read(recovery.HOME / 'court_246_resume_v1/results/025.json')
    recovery.atomic(recovery.WORK / ('citation-replay-' + __import__('datetime').datetime.now(__import__('datetime').timezone.utc).strftime('%Y%m%dT%H%M%S') + '.json'), {'audit': result, 'published': previous})
    rebound = compare_published(result, previous)
    recovery.atomic(recovery.WORK / 'citation-native-audit.json', {'case': '025', 'time': recovery.now(), 'passed': True, 'model_calls': 0, 'native_writes': 0, 'audit': result, 'provenance_rebinding_after_local_unsent_failure': rebound})
    print(json.dumps({'passed': True, 'singles': result['completed_singles'], 'means': result['completed_means'], 'model_calls': 0, 'native_writes': 0}))


if __name__ == '__main__':
    main()
