import hashlib,json,sys
from pathlib import Path
r=Path(sys.argv[1]);m=json.loads((r/'REVIEW_MANIFEST.json').read_bytes())
actual={p.relative_to(r).as_posix() for p in r.rglob('*') if p.is_file()}
assert actual==set(m['files'])|{'REVIEW_MANIFEST.json'}
for n,h in m['files'].items():
 p=r/n;assert p.resolve().is_relative_to(r.resolve());assert hashlib.sha256(p.read_bytes()).hexdigest()==h,n
print('Verified',m['case_id'],len(m['files']),'members',m['purpose'])
