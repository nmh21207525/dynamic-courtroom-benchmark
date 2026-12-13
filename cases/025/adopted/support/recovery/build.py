import hashlib
import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent
HOME = Path(r'/srv/example-user').resolve()
ORIGINAL = HOME / 'court_finish_024_025_032_v3.zip'


def build():
    with zipfile.ZipFile(ORIGINAL) as source:
        stream = source.read('largeio24.py').decode().replace('024', '025')
        stream = stream.replace("ensure(0<n<=ROW_CAP,'single model request exceeds streaming row bound')", "ensure(n>0,'empty model request')")
        stream = stream.replace("ensure(a is not None and len(rows)<MAX_OBJECTS,'unbound request row')", "ensure(a is not None,'unbound request row')")
        stream = stream.replace("    ensure(opening+1+n-closing<=BODY_CAP,'non-history fields exceed bounded 128 MiB; state preserved')\n", '')
        stream = stream.replace("                ensure(f.tell()-a<=ROW_CAP,'current model request exceeds streaming row bound')\n", '')
        stream = stream.replace('ROW_CAP=64*M\nBODY_CAP=128*M\nMAX_OBJECTS=200000\n', '')
        target = ROOT / 'launcher.zip'
        with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as output:
            for entry in source.infolist():
                if entry.filename != '__main__.py':
                    output.writestr(entry, source.read(entry.filename))
            output.writestr('_streambase25.py', stream)
            for name in ('recovery25.py', 'stream25.py', 'citation25.py', 'alias25.py'):
                output.writestr(name, (ROOT / name).read_bytes())
            output.writestr('__main__.py', 'from recovery25 import main\nraise SystemExit(main())\n')
    return {'launcher_sha256': hashlib.file_digest(target.open('rb'), 'sha256').hexdigest(),
            'original_sha256': hashlib.file_digest(ORIGINAL.open('rb'), 'sha256').hexdigest()}


if __name__ == '__main__':
    print(json.dumps(build()))
