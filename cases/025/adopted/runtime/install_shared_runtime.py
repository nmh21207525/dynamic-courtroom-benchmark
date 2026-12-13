"""Install one verified shared runtime into a new directory; preserve originals."""
import argparse,hashlib,json,os,shutil
from pathlib import Path

def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def read(path):return json.loads(path.read_text(encoding='utf8'))

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--destination',type=Path,required=True);parser.add_argument('--reference',type=Path)
    args=parser.parse_args();source=Path(__file__).resolve().parent;destination=args.destination.resolve()
    if destination.exists() or destination.is_relative_to(source) or source.is_relative_to(destination):raise ValueError('Use a new destination separate from the release.')
    manifest=read(source/'shared_runtime_manifest.json')
    for rel,h in manifest['core_files'].items():
        if digest(source/rel)!=h:raise ValueError('Runtime core checksum mismatch:'+rel)
    if args.reference:
        reference=args.reference.resolve()
        if destination.is_relative_to(reference) or reference.is_relative_to(destination):raise ValueError('Preserve the original reference outside the installation.')
        for rel,h in read(source/'reference_runtime.json')['protected_code'].items():
            if digest(reference/rel)!=h:raise ValueError('Original reference checksum mismatch:'+rel)
        for folder,expected in read(source/'reference_runtime.json')['original_case_inputs'].items():
            if digest(reference/folder/'data_origin.json')!=expected['data_origin_sha256']:raise ValueError('Original case manifest changed:'+folder)
            for rel,h in expected['files'].items():
                if digest(reference/folder/rel)!=h:raise ValueError('Original case input changed:'+folder+'/'+rel)
    # Only immutable release inputs exist here; caches/results are never copied.
    excluded=shutil.ignore_patterns('__pycache__','*.pyc','runs','scores','call_cache','freeze.json','offline_freeze.json','.run.lock')
    shutil.copytree(source,destination,ignore=excluded)
    if args.reference:
        for name in ['005_Williams','006_Wilson']:
            case_source=reference/name;case_target=destination/name
            if case_target.exists():raise ValueError('Reference case collision:'+name)
            case_target.mkdir()
            for folder in ['world','legal_corpus','rubric','source_reference']:shutil.copytree(case_source/folder,case_target/folder)
            for name2 in ['data_origin.json','README.md']:shutil.copyfile(case_source/name2,case_target/name2)
        config=read(destination/'reference_runtime.json');config['default_path']=os.path.relpath(reference,destination).replace('\\','/')
        (destination/'reference_runtime.json').write_text(json.dumps(config,indent=2)+'\n',encoding='utf8')
    print(json.dumps(dict(status='installed',destination=str(destination),runtime_version=manifest['version'],original_reference_preserved=True,legacy_examples_included=bool(args.reference))))

if __name__=='__main__':main()
