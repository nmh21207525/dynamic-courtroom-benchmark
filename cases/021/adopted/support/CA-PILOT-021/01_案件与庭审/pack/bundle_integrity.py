"""Read-only fixed3 package verification. Never consult, copy or delete run records."""
import hashlib, json
from pathlib import Path

def fingerprint(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1<<20),b''): h.update(chunk)
    return h.hexdigest()

def verify(pack):
    p=Path(pack).absolute()
    if p!=p.resolve():raise ValueError('fixed3 pack must not be a symlink')
    mpath=p/'fixed3_release.json'
    if mpath.resolve()!=mpath:raise ValueError('release metadata is redirected')
    m=json.loads(mpath.read_text())
    expected=m['files']
    if not expected or m['schema']!='strict-three-session-v2-release-1':raise ValueError('unknown fixed3 release')
    for rel,h in expected.items():
        f=p/rel
        if not f.is_relative_to(p) or f!=f.resolve() or not f.is_file() or fingerprint(f)!=h:
            raise ValueError('missing or changed fixed3 input: '+rel)
    for d in ('runtime/engine','runtime/scoring'):
        for f in (p/d).rglob('*.py'):
            if f.relative_to(p).as_posix() not in expected:raise ValueError('unexpected executable source: '+str(f))
    return m
