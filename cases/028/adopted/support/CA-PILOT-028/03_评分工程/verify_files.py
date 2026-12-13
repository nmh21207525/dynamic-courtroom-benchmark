"""Verify file bytes after extraction. No model calls."""
import hashlib,json,sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
m=json.loads((root/'SHA256.json').read_text(encoding='utf8'))
if m['scope']!=root.name:print('Note: extracted folder has been renamed (contents will still be checked).')
seen=set()
for row in m['files']:
 name=row['path'];p=root/name
 if name in seen or p.resolve()!=p or root not in p.parents or not p.is_file():raise SystemExit('Missing/redirected/duplicate: '+name)
 seen.add(name);h=hashlib.sha256()
 with p.open('rb') as f:
  for chunk in iter(lambda:f.read(1048576),b''):h.update(chunk)
 if h.hexdigest()!=row['sha256']:raise SystemExit('File changed: '+name)
actual={p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_symlink() or not p.is_dir()}
if actual!=seen|{'SHA256.json'}:raise SystemExit('Unexpected or missing files: '+', '.join(sorted(actual^(seen|{'SHA256.json'}))[:5]))
print('Verified '+m['scope']+'; '+str(len(seen))+' inventory files. No model calls.')
