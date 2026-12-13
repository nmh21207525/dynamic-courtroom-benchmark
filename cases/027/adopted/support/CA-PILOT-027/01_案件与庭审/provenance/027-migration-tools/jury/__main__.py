from pathlib import Path
import zipfile,tempfile,subprocess,sys
with tempfile.TemporaryDirectory(prefix='court-jury-two-') as t:
    with zipfile.ZipFile(sys.argv[0]) as z:
        for name in ('stage.py','migration_new.py','pins.json','r027.py','r032.py'):
            (Path(t)/name).write_bytes(z.read(name))
    sys.exit(subprocess.call([sys.executable,'-B','-u',str(Path(t)/'stage.py'),*sys.argv[1:]]))
