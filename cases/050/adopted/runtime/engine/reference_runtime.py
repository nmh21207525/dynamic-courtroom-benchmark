"""Verified original example dependency; never silently substitute another version."""
import functools,hashlib,importlib,json,os,sys,types
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

@functools.lru_cache(maxsize=1)
def reference_root():
    metadata=json.loads((ROOT/'reference_runtime.json').read_text(encoding='utf8'))
    value=os.environ.get('LEGAL_REFERENCE_RUNTIME')
    path=Path(value).resolve() if value else (ROOT/metadata['default_path']).resolve()
    for rel,expected in metadata['protected_code'].items():
        p=path/rel
        if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=expected:
            raise RuntimeError('reference_runtime_missing_or_changed:'+rel)
    return path

@functools.lru_cache(maxsize=None)
def reference_module(name):
    root=reference_root();prefix='_court_reference'
    if prefix not in sys.modules:
        package=types.ModuleType(prefix);package.__path__=[str(root)]
        sys.modules[prefix]=package
    return importlib.import_module(prefix+'.'+name)
