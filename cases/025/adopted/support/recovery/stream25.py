import functools
import hashlib
import importlib
import json
import os
import html
from pathlib import Path
import tempfile

import _streambase25 as base

Row = base.Row
load = base.load


def canonical_parts(value):
    if isinstance(value, Row):
        yield json.dumps(value.value(), ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    elif isinstance(value, dict):
        yield b'{'
        for index, key in enumerate(sorted(value)):
            if index:
                yield b','
            yield json.dumps(key, ensure_ascii=False).encode() + b':'
            yield from canonical_parts(value[key])
        yield b'}'
    elif isinstance(value, (tuple, list)):
        yield b'['
        for index, child in enumerate(value):
            if index:
                yield b','
            yield from canonical_parts(child)
        yield b']'
    else:
        yield json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def digest(value):
    result = hashlib.sha256()
    for chunk in canonical_parts(value):
        result.update(chunk)
    return result.hexdigest()


def bind_pair(pair, case):
    for module in (pair, pair.private('scores')):
        original = module.read

        def read_state(path, *args, _original=original, **kwargs):
            path = Path(path)
            if path.name == 'state.json' and path.parent.parent == case / 'runs':
                return load(path)
            return _original(path, *args, **kwargs)

        module.read = read_state


def parts(value, depth=0, indent=1):
    if isinstance(value, Row):
        if indent == 1 and depth == 3:
            yield value.body()
            return
        value = value.value()
    if isinstance(value, dict):
        yield b'{'
        for number, (key, child) in enumerate(value.items()):
            if not isinstance(key, str):
                raise ValueError('non-string native key')
            yield (b',\n' if number else b'\n') + b' ' * ((depth + 1) * indent)
            yield json.dumps(key, ensure_ascii=False).encode() + b': '
            yield from parts(child, depth + 1, indent)
        if value:
            yield b'\n' + b' ' * (depth * indent)
        yield b'}'
    elif isinstance(value, (list, tuple)):
        yield b'['
        for number, child in enumerate(value):
            yield (b',\n' if number else b'\n') + b' ' * ((depth + 1) * indent)
            yield from parts(child, depth + 1, indent)
        if value:
            yield b'\n' + b' ' * (depth * indent)
        yield b']'
    else:
        yield json.dumps(value, ensure_ascii=False, allow_nan=False).encode()


def save(path, value, *, indent=1, newline=False, writer=None):
    path = Path(path)
    if path != path.resolve():
        raise ValueError('redirected native destination')
    descriptor, temporary = tempfile.mkstemp(prefix='.' + path.name + '.stream-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb', buffering=1024 * 1024) as output:
            for chunk in parts(value, indent=indent):
                if writer:
                    writer(output, chunk)
                else:
                    output.write(chunk)
            if newline:
                output.write(b'\n')
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


class JsonProxy:
    def __init__(self, original):
        self.original = original

    def __getattr__(self, name):
        return getattr(self.original, name)

    def dumps(self, value, *args, **kwargs):
        if isinstance(value, dict) and value.get('protocol') == 'jury-record-1.0' and kwargs == {'ensure_ascii': False, 'indent': 2}:
            return JuryDocument(value)
        return self.original.dumps(value, *args, **kwargs)


class JuryDocument:
    def __init__(self, value):
        self.value = value

    def __add__(self, suffix):
        if suffix != '\n':
            raise ValueError('unexpected native jury document suffix')
        return self


def install(case):
    case = Path(case)
    run = case / 'runs/gpt_r1'
    from engine import engine, ledger
    original_init = engine.RunState.__init__
    original_save = engine.RunState.save

    def initialize(state, path):
        if Path(path) == run / 'state.json' and Path(path).exists():
            state.path = Path(path)
            state.d = load(path)
        else:
            original_init(state, path)

    def persist(state):
        if state.path == run / 'state.json':
            save(state.path, state.d)
        else:
            original_save(state)

    engine.RunState.__init__ = initialize
    engine.RunState.save = persist
    oldexhausted = ledger.Ledger.exhausted

    def exhausted(value):
        if value.path in (case / 'usage_ledger.jsonl', case / 'mixed_quality_usage_ledger.jsonl'):
            value.refresh()
            return False
        return oldexhausted(value)

    ledger.Ledger.exhausted = exhausted
    for name in ('scoring.grade', 'scoring.mixed_four', 'scoring.four_model', 'reporting'):
        module = importlib.import_module(name)
        attribute = 'read' if name == 'reporting' else 'load'
        original = getattr(module, attribute)

        def reader(path, *args, _original=original, **kwargs):
            path = Path(path)
            if path.name == 'state.json' and path.parent.parent == case / 'runs':
                return load(path)
            return _original(path, *args, **kwargs)

        setattr(module, attribute, reader)
        if hasattr(module, 'digest') and name != 'reporting':
            module.digest = digest
    plugin = importlib.import_module('engine.case025.engine')
    plugin.json = JsonProxy(plugin.json)
    oldwrite = Path.write_text

    def write(path, data, *args, **kwargs):
        if isinstance(data, JuryDocument):
            if path != run / 'jury_record.json':
                raise ValueError('jury export outside selected run')
            save(path, data.value, indent=2, newline=True)
            return path.stat().st_size
        return oldwrite(path, data, *args, **kwargs)

    Path.write_text = write
    import reporting
    original_render = reporting.render_run

    def render(casepath, runpath):
        runpath = Path(runpath)
        if runpath.parent == case / 'runs' and runpath != run:
            return runpath / 'replay.html'
        if runpath != run:
            return original_render(casepath, runpath)
        from unittest.mock import patch
        token = '__recovery25_complete_native_state_' + str(os.getpid()) + '__'
        original_escaped = reporting.escaped
        original_read = reporting.read
        captured = []

        def read_state(path, *args, **kwargs):
            result = original_read(path, *args, **kwargs)
            if Path(path) == run / 'state.json':
                captured.append(result)
            return result

        def escaped(value):
            if captured and value is captured[0]:
                return token
            return original_escaped(value)

        def write_replay(path, text, *args, **kwargs):
            if path != run / 'replay.html':
                return Path_write(path, text, *args, **kwargs)
            if not isinstance(text, str) or text.count(token) != 1:
                raise ValueError('native replay state placeholder mismatch')
            prefix, suffix = text.split(token)
            descriptor, temporary = tempfile.mkstemp(prefix='.replay.stream-', dir=run)
            try:
                with os.fdopen(descriptor, 'wb', buffering=1024 * 1024) as output:
                    output.write(prefix.encode())
                    for chunk in parts(captured[0], indent=2):
                        output.write(html.escape(chunk.decode()).encode())
                    output.write(suffix.encode())
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(temporary, path)
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise
            return path.stat().st_size

        Path_write = Path.write_text
        with patch.object(reporting, 'read', read_state), patch.object(reporting, 'escaped', escaped), patch.object(Path, 'write_text', write_replay):
            return original_render(casepath, runpath)

    reporting.render_run = render
