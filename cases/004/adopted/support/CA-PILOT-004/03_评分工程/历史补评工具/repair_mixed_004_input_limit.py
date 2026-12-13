"""Lossless JSON record-table encoding for a bounded text-only model input.

No source string is changed and no record is removed.  This codec saves repeated
object-key text; the receiver expands every table before interpreting it.
"""
from __future__ import annotations

import copy
import json
from typing import Any


TABLE_KEY = "$record_table"
MISSING_KEY = "$missing_field"
ENCODING = "exact_record_tables_v1"
CLI_MAX_INPUT_CHARS = 1_048_576
DECODE_INSTRUCTION = """本次输入另使用 exact_record_tables_v1 无损表示：只有一个 $record_table 键的对象代表一组原始记录（数组），其 columns 列出字段名，rows 中每一行按列顺序给出字段值；先将每行还原为对象，再按原行顺序还原数组。单元格若恰为 {\"$missing_field\":true}，表示原记录没有该字段（不是 null）；其他值包括 null 必须原样保留。表格可嵌套，需递归还原；字符串中的内容不作此转换。还原表格后，再按原有 exact_text_refs_v1 的 $text_ref 和 $text_parts 规则理解原文。所有评分项、事件、时间顺序、文件版本和原文字符均完整保留，没有摘要或删节；表格列名和行位置不构成新的证据编号。"""


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def _check_input(value: Any) -> None:
    if isinstance(value, dict):
        if any(not isinstance(k, str) for k in value):
            raise ValueError("JSON record field names must be strings")
        if TABLE_KEY in value or MISSING_KEY in value:
            raise ValueError("Reserved record-table marker already exists in input")
        for child in value.values():
            _check_input(child)
    elif isinstance(value, list):
        for child in value:
            _check_input(child)
    elif value is None or type(value) in (str, int, float, bool):
        return
    else:
        raise ValueError("Record-table codec accepts JSON values only")


def encode_tables(payload: Any) -> Any:
    """Return a smaller representation if possible, with exact roundtrip proof.

    ``criteria`` remains inline and unchanged. Mixed arrays remain arrays; an
    array containing only records may become a table when this is shorter.
    """
    _check_input(payload)
    # Also reject NaN and infinity before any output can be accepted.
    canonical(payload)

    def encode(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: copy.deepcopy(child) if key == "criteria" else encode(child)
                    for key, child in value.items()}
        if not isinstance(value, list):
            return value
        ordinary = [encode(child) for child in value]
        if len(ordinary) < 2 or not all(isinstance(row, dict) for row in ordinary):
            return ordinary
        # A child encoded as a table is itself an encoding wrapper, not a row.
        if any(TABLE_KEY in row or MISSING_KEY in row for row in ordinary):
            return ordinary
        columns = sorted({key for row in ordinary for key in row})
        missing = {MISSING_KEY: True}
        table = {TABLE_KEY: {
            "columns": columns,
            "rows": [[row[key] if key in row else missing for key in columns]
                     for row in ordinary],
        }}
        return table if len(canonical(table)) < len(canonical(ordinary)) else ordinary

    encoded = encode(payload)
    if decode_tables(encoded) != payload:
        raise ValueError("Record-table roundtrip did not preserve the source input")
    if len(canonical(encoded)) > len(canonical(payload)):
        raise ValueError("Record-table transform unexpectedly enlarged the input")
    return encoded


def decode_tables(encoded: Any) -> Any:
    """Expand tables and verify their structure; source text remains untouched."""
    def decode(value: Any) -> Any:
        if isinstance(value, list):
            return [decode(child) for child in value]
        if not isinstance(value, dict):
            return value
        if MISSING_KEY in value:
            raise ValueError("Missing-field marker is valid only as a table cell")
        if TABLE_KEY not in value:
            return {key: decode(child) for key, child in value.items()}
        if set(value) != {TABLE_KEY}:
            raise ValueError("Malformed record-table wrapper")
        table = value[TABLE_KEY]
        if not isinstance(table, dict) or set(table) != {"columns", "rows"}:
            raise ValueError("Malformed record-table fields")
        columns, rows = table["columns"], table["rows"]
        if (not isinstance(columns, list) or
                any(not isinstance(key, str) for key in columns) or
                len(columns) != len(set(columns)) or
                TABLE_KEY in columns or MISSING_KEY in columns or
                not isinstance(rows, list)):
            raise ValueError("Malformed record-table columns or rows")
        restored = []
        for row in rows:
            if not isinstance(row, list) or len(row) != len(columns):
                raise ValueError("Record-table row has the wrong number of cells")
            record = {}
            for key, cell in zip(columns, row):
                if isinstance(cell, dict) and set(cell) == {MISSING_KEY}:
                    if cell[MISSING_KEY] is not True:
                        raise ValueError("Malformed missing-field marker")
                    continue
                record[key] = decode(cell)
            restored.append(record)
        return restored

    return decode(encoded)


def input_metrics(text: str) -> dict:
    """Lengths are diagnostics; enforce the observed CLI character limit only."""
    return {"characters": len(text), "utf8_bytes": len(text.encode("utf-8")),
            "cli_character_limit": CLI_MAX_INPUT_CHARS,
            "within_cli_character_limit": len(text) <= CLI_MAX_INPUT_CHARS}


# Standalone recovery layer; the codec above is embedded at packaging time.
import argparse
import contextlib
import fcntl
import getpass
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import shutil
import sys
from datetime import datetime, timezone

REPAIR_VERSION = 'mixed-004-input-tables-v1'
CASE, RUN, GRADER = '004', 'gpt_r1_rerun_v2', 'gpt'
NEW_REQUEST_BUDGET = 3
MARGIN = 8192


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def json_hash(value):
    return sha_bytes(canonical(value).encode('utf-8'))


def save_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    tmp.replace(path)


def now():
    return datetime.now(timezone.utc).isoformat()


def measurements(text):
    return {'characters': len(text), 'utf16_units': len(text.encode('utf-16-le')) // 2,
            'utf8_bytes': len(text.encode('utf-8'))}


def read_limit_evidence(target):
    """Bind the observed limit to the exact saved, rejected request."""
    raw = read_json(target / 'model_subset/grader_gpt.json')
    failed = [a for a in raw.get('attempts', []) if a.get('status') == 'request_failed']
    transports = target / 'model_subset/model_gpt/transport.jsonl'
    rows = []
    if transports.is_file():
        for line in transports.read_text(encoding='utf-8').splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get('status') == 'failed':
                rows.append(row)
    for attempt in reversed(failed):
        number = attempt['application_attempt']
        reqfile = target / 'model_subset/model_gpt' / f'request-{number:03d}.json'
        if not reqfile.is_file():
            continue
        req = read_json(reqfile)
        body = req['request']
        if req.get('request_sha256') != json_hash(body):
            raise ValueError('历史请求指纹不匹配，未修改或发送任何评分。')
        for row in reversed(rows):
            if row.get('request_sha256') != req['request_sha256']:
                continue
            evidence = row.get('transport_evidence') or {}
            stderr = str(evidence.get('stderr_tail', ''))
            if 'input_too_large' not in stderr:
                continue
            maximum = re.search(r'"max_chars"\s*:\s*(\d+)', stderr)
            actual = re.search(r'"actual_chars"\s*:\s*(\d+)', stderr)
            if not maximum or not actual:
                continue
            maximum, actual = int(maximum[1]), int(actual[1])
            if maximum != CLI_MAX_INPUT_CHARS or actual <= maximum:
                raise ValueError('本恢复脚本只处理已确认的 1048576 输入限制。')
            lengths = measurements(body['input'])
            matched = [name for name, value in lengths.items() if value == actual]
            # If a CLI reports another unit, do not guess away its limit.
            metrics = matched or list(lengths)
            return {'application_attempt': number, 'request_sha256': req['request_sha256'],
                    'max_chars': maximum, 'reported_actual_chars': actual,
                    'original_input_lengths': lengths, 'limit_metrics': metrics,
                    'metric_match_exact': bool(matched)}
    raise ValueError('未找到与已保存请求对应的 input_too_large 错误；未进行盲目重试。')


def wire_request(body, limit_info):
    payload = json.loads(body['input'])
    packed = encode_tables(payload)
    if decode_tables(packed) != payload:
        raise ValueError('无损还原失败；未发送请求。')
    # Criteria and reference registries must remain directly readable, unchanged.
    for name in ('criteria', 'allowed_evidence', 'allowed_behavior_evidence', 'allowed_source_evidence'):
        if packed.get(name) != payload.get(name):
            raise ValueError('评分项或引用注册表发生改变；未发送请求。')
    wire = copy.deepcopy(body)
    wire['input'] = canonical(packed)
    wire['instructions'] += '\n' + DECODE_INSTRUCTION
    lengths = measurements(wire['input'])
    usable = limit_info['max_chars'] - MARGIN
    if any(lengths[key] > usable for key in limit_info['limit_metrics']):
        raise ValueError('无损编码后仍超过输入安全界限；未调用模型、未消耗评分请求次数。'
                         + canonical({'before': measurements(body['input']), 'after': lengths,
                                      'guard': usable, 'metrics': limit_info['limit_metrics']}))
    return wire, {'encoding': ENCODING, 'round_trip_verified': True,
                  'criteria_unchanged': True, 'reference_registry_unchanged': True,
                  'source_request_sha256': json_hash(body), 'wire_request_sha256': json_hash(wire),
                  'before': measurements(body['input']), 'after': lengths,
                  'checked_metrics': limit_info['limit_metrics'], 'guard': usable,
                  'prompt_byte_identical': False, 'record_or_rubric_content_removed': False}


def budget_plan(raw, prior=None):
    used = raw.get('application_calls_used')
    if type(used) is not int or used < 0:
        raise ValueError('原请求计数无效。')
    if prior is not None:
        original = prior.get('original_calls_used')
        maximum = prior.get('max_application_calls')
        if (prior.get('version') != REPAIR_VERSION or type(original) is not int or original < 0
                or type(maximum) is not int or prior.get('new_request_budget') != NEW_REQUEST_BUDGET
                or maximum != original + NEW_REQUEST_BUDGET or used < original or used > maximum):
            raise ValueError('恢复记录或累计计数不一致，禁止重置预算。')
        return prior
    return {'version': REPAIR_VERSION, 'original_calls_used': used,
            'original_attempts_sha256': json_hash(raw.get('attempts', [])),
            'new_request_budget': NEW_REQUEST_BUDGET,
            'max_application_calls': used + NEW_REQUEST_BUDGET,
            'reason': 'Local CLI input_too_large; retain old attempts; allow one corrected evaluation and two item repairs.',
            'created_at': now()}


def protected_files(matrix, target, jobs):
    paths = []
    for job in jobs:
        folder = matrix / job['case_id'] / job['run_id']
        if folder != target:
            paths += [p for p in folder.rglob('*') if p.is_file()]
    for rel in ('selected_full/grader_seed.json', 'model_subset/grader_seed.json', 'origins/seed.json',
                'bundle.json', 'model_bundle.json', 'partition.json', 'input_fingerprint.json'):
        path = target / rel
        if path.is_file():
            paths.append(path)
    paths += [matrix / 'mixed_manifest.json']
    return {str(p): sha_bytes(p.read_bytes()) for p in paths}


def verify_protected(snapshot):
    changed = [name for name, digest in snapshot.items()
               if not Path(name).is_file() or sha_bytes(Path(name).read_bytes()) != digest]
    if changed:
        raise ValueError('保护文件发生变化：' + ', '.join(changed[:5]))


class RecoveryClient:
    def __init__(self, transport, target, sidecar, limit_info):
        self.transport, self.target, self.sidecar, self.limit_info = transport, target, sidecar, limit_info

    def __call__(self, body):
        wire, audit = wire_request(body, self.limit_info)
        number = read_json(self.target / 'model_subset/grader_gpt.json')['application_calls_used']
        path = self.sidecar / f'wire-request-{number:03d}.json'
        if path.exists():
            raise ValueError('恢复请求文件已存在；禁止覆盖原请求。')
        save_json(path, {'version': REPAIR_VERSION, 'application_attempt': number,
                         'logical_request': body, 'wire_request': wire, 'audit': audit, 'created_at': now()})
        print('[输入核对] 无损表格编码；' + canonical(audit['before']) + ' -> ' + canonical(audit['after']), flush=True)
        result = self.transport(wire)
        result['input_representation_recovery'] = {**audit, 'version': REPAIR_VERSION,
                                                 'wire_request_file': str(path)}
        return result


def run_recovery(args):
    root = Path(args.root).expanduser().resolve()
    matrix = Path(args.out).expanduser().resolve() if args.out else root / 'mixed_results/v1'
    target = matrix / CASE / RUN
    sys.path.insert(0, str(root))
    sys.dont_write_bytecode = True
    import run_mixed
    from full_scoring import model_grade as mg
    from full_scoring.inputs import build_bundle
    from mixed_scoring import worker
    from mixed_scoring.core import partition, make_model_bundle, validate_model_result

    if not (matrix / 'mixed_manifest.json').is_file():
        raise ValueError('原合并结果目录不存在；本脚本不会另起庭审或新建评分任务。')
    with (matrix / '.mixed.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('已有评分进程运行；请等它结束后再执行本恢复脚本。') from None
        frozen = read_json(matrix / 'mixed_manifest.json')
        jobs = frozen['jobs']
        config = read_json(matrix / 'transport_config.json')
        # Reuse the unchanged original freeze verification, including all sources.
        reuse = Path(frozen['reuse_full_root']) if frozen.get('reuse_full_root') else None
        run_mixed.freeze(matrix, jobs, config, reuse)
        job = next(j for j in jobs if j['case_id'] == CASE and j['run_id'] == RUN)
        full = build_bundle(root, CASE, Path(job['case_root']), Path(job['run_dir']))
        mapping = partition(full, Path(job['case_root']))
        subset = make_model_bundle(full, mapping)
        for name, value in [('bundle.json', full), ('partition.json', mapping), ('model_bundle.json', subset)]:
            if read_json(target / name) != value:
                raise ValueError('冻结输入不一致：' + name)
        raw_path = target / 'model_subset/grader_gpt.json'
        raw = read_json(raw_path)
        checked = validate_model_result(full, mapping, raw, GRADER)
        if checked['status'] == 'completed':
            worker.refresh(target, full, mapping)
            summaries = run_mixed.refresh(matrix, jobs)
            print('[已经完成] GPT评分不重复调用；汇总 ' + str(sum(s['status'] == 'completed' for s in summaries)) + '/' + str(len(jobs)))
            return 0
        if raw.get('bundle_sha256') != mg.bundle_identity_hash(subset):
            raise ValueError('待定GPT评分不属于当前完整记录。')
        snapshot = protected_files(matrix, target, jobs)
        sidecar = target / 'input_size_recovery_v1'
        info_path = sidecar / 'recovery.json'
        prior = read_json(info_path) if info_path.exists() else None
        if prior:
            limit_info = prior['limit_evidence']
            if prior.get('logical_input_sha256') != raw.get('input_sha256'):
                raise ValueError('恢复输入身份已改变。')
            if prior.get('addon_sha256') != sha_bytes(Path(__file__).read_bytes()):
                raise ValueError('恢复脚本版本已改变，未混用新的序列化规则。')
        else:
            limit_info = read_limit_evidence(target)
        plan = budget_plan(raw, prior)
        if prior and json_hash(raw.get('attempts', [])[:prior['original_calls_used']]) != prior['original_attempts_sha256']:
            raise ValueError('历史失败记录已改变，不能继续。')
        applicable = [i for i in subset['items'] if i['applicable'] is True]
        body = {'model': mg.MODELS['gpt'], 'instructions': mg.INSTRUCTION,
                'input': mg.canonical(mg._pack(mg._payload(subset, applicable), root)),
                'reasoning': {'effort': 'high'}, 'max_output_tokens': 32768,
                'text': {'format': {'type': 'json_schema', 'name': 'full_rubric_scores',
                                    'schema': mg.response_schema(len(applicable)), 'strict': True}}}
        fields = ('codex_executable', 'packy_base_url', 'ark_base_url', 'timeout', 'max_input_chars')
        effective = {k: config[k] for k in fields if k in config}
        expected = mg.digest({'body': body, 'source_hashes': subset.get('input_sources', {}),
                              'items': subset['items'], 'config': effective})
        if expected != raw.get('input_sha256'):
            raise ValueError('原评分请求配置或输入已改变，未发送新请求。')
        wire, audit = wire_request(body, limit_info)
        print('[离线通过] 完整记录与rubric未变，表格展开后完全一致。', flush=True)
        print('[输入长度] ' + canonical({'before': audit['before'], 'after': audit['after'],
                                         'checked_metrics': audit['checked_metrics'], 'limit': limit_info['max_chars']}), flush=True)
        print('[范围] 只补004/gpt_r1_rerun_v2的GPT评分；其他成绩保留。', flush=True)
        print('[请求额度] 历史累计 ' + str(raw['application_calls_used']) + '；恢复累计上限 '
              + str(plan['max_application_calls']) + '；再次运行不重置。', flush=True)
        if not args.run:
            print('[离线检查完成] 未调用模型；加 --run --prompt-key 执行补评。')
            return 0
        if raw['application_calls_used'] >= plan['max_application_calls']:
            raise ValueError('本次恢复预算已用完；已接受项目保留，未重置计数。')
        if args.prompt_key:
            os.environ['PACKY_API_KEY'] = getpass.getpass('Packy / GPT API key（隐藏，仅本进程）: ').strip()
        if not os.environ.get('PACKY_API_KEY'):
            raise ValueError('缺少GPT密钥；使用 --prompt-key 隐藏输入。')
        if any(s in canonical(wire) for s in mg._secrets()):
            raise ValueError('输入包含密钥，未保存或发送。')
        if not prior:
            backup = sidecar / 'before'
            for rel in ('model_subset/grader_gpt.json', 'model_subset/model_gpt/manifest.json',
                        'origins/gpt.json', 'combined.json', 'summary.json', 'report.html'):
                source = target / rel
                if source.exists():
                    dest = backup / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, dest)
            plan.update(limit_evidence=limit_info, logical_input_sha256=raw['input_sha256'],
                        initial_preflight=audit, original_code_unchanged=True,
                        addon_sha256=sha_bytes(Path(__file__).read_bytes()),
                        note='仅改变输入序列化表示；实际发送请求另存，提示字节不宣称相同。')
            save_json(info_path, plan)
        old_budget = mg.MAX_APPLICATION_CALLS
        mg.MAX_APPLICATION_CALLS = plan['max_application_calls']
        try:
            transport = mg._TransportClient('gpt', root, target / 'model_subset/model_gpt', effective)
            client = RecoveryClient(transport, target, sidecar, limit_info)
            with (sidecar / 'terminal.log').open('a', encoding='utf-8') as log:
                with contextlib.redirect_stdout(run_mixed.Tee(sys.stdout, log)), contextlib.redirect_stderr(run_mixed.Tee(sys.stderr, log)):
                    with contextlib.redirect_stdout(worker.SubsetLog(sys.stdout)):
                        mg.grade(subset, 'gpt', target / 'model_subset', root, config, client=client)
        finally:
            mg.MAX_APPLICATION_CALLS = old_budget
            verify_protected(snapshot)
        updated = read_json(raw_path)
        updated['input_representation_recovery'] = {'version': REPAIR_VERSION, 'record_content_unchanged': True,
            'prompt_byte_identical': False, 'audit_file': str(info_path),
            'prior_attempts_preserved': True, 'cumulative_budget': plan['max_application_calls']}
        save_json(raw_path, updated)
        origin_path = target / 'origins/gpt.json'
        origin = read_json(origin_path) if origin_path.exists() else {'mode': 'model_subset_review'}
        origin.update(input_size_recovery=str(info_path),
                      note='仅对模型负责项评分；完整记录经无损表格编码发送，历史超长失败及实际请求单独保留。')
        save_json(origin_path, origin)
        result = worker.refresh(target, full, mapping)
        summaries = run_mixed.refresh(matrix, jobs)
        verify_protected(snapshot)
        complete = sum(s['status'] == 'completed' for s in summaries)
        print(json.dumps({'case': CASE, 'run': RUN, 'status': result['status'],
                          'scores': {g: {'status': result['scores'][g]['status'],
                                          'percent': result['scores'][g].get('percent')} for g in ('gpt', 'seed')}}, ensure_ascii=False))
        print('[汇总] ' + str(complete) + '/' + str(len(jobs)) + '条轨迹的两份合并成绩完成。')
        print('[报告] ' + str(matrix / 'report.html'))
        print('[CSV] ' + str(matrix / 'results.csv'))
        if result['scores']['gpt']['status'] != 'completed':
            path = target / 'model_subset/model_gpt/transport.jsonl'
            if path.is_file():
                last_failure = None
                for line in path.read_text(encoding='utf-8').splitlines():
                    try:
                        entry = json.loads(line)
                    except ValueError:
                        continue
                    if entry.get('status') == 'failed':
                        last_failure = entry
                if last_failure:
                    evidence = last_failure.get('transport_evidence') or {}
                    brief = {'error_code': last_failure.get('error_code'),
                             'stderr_tail': str(evidence.get('stderr_tail', ''))[-2000:],
                             'last_events': evidence.get('native_events', [])[-2:]}
                    print('[最近传输失败，仅供诊断] ' + json.dumps(mg._redact(brief), ensure_ascii=False))
            print('[仍待定] 已保存有效项目和具体原因；重新执行本恢复命令可继续剩余额度。')
            return 2
        return 0


def main():
    parser = argparse.ArgumentParser(description='仅恢复004第一条GPT轨迹的超长输入评分；不重跑庭审。')
    parser.add_argument('--root', default='/srv/example-user/legal_mixed_scoring_lite')
    parser.add_argument('--out')
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--prompt-key', action='store_true')
    args = parser.parse_args()
    try:
        return run_recovery(args)
    except Exception as exc:
        message = str(exc)
        for name in ('PACKY_API_KEY', 'ARK_API_KEY', 'LEGAL_BENCHMARK_CODEX_API_KEY'):
            if os.environ.get(name):
                message = message.replace(os.environ[name], '[REDACTED]')
        message = re.sub(r'(?:sk-|ark-)[A-Za-z0-9_-]{12,}', '[REDACTED]', message)
        print('[恢复未完成] ' + type(exc).__name__ + ': ' + message[:3000], file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
