"""Verify this installed casepack only. Mutable runs are never sources of trust."""
import hashlib,json
from pathlib import Path

def fingerprint(f):
    h=hashlib.sha256()
    with f.open('rb') as stream:
        for s in iter(lambda:stream.read(1<<20),b''):h.update(s)
    return h.hexdigest()

def verify(pack):
    p=Path(pack).absolute()
    if p!=p.resolve():raise ValueError('redirected package directory')
    meta=p/'release.json'
    if meta.resolve()!=meta:raise ValueError('redirected release index')
    m=json.loads(meta.read_bytes());files=m['files']
    if m['protocol']!='fixed-four-native-v1' or set(m['cases'])!={'027','028','032','033'} or not files:raise ValueError('wrong release')
    for rel,h in files.items():
        f=p/rel
        if not f.is_relative_to(p) or f!=f.resolve() or not f.is_file() or fingerprint(f)!=h:raise ValueError('missing or modified released input: '+rel)
    for cid in m['cases']:
        for d in ('engine','scoring'):
            for f in (p/'native'/cid/d).rglob('*.py'):
                if f.relative_to(p).as_posix() not in files:raise ValueError('unregistered source: '+str(f))
    return m
