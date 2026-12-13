"""Combine the retained real lawyer failure and the sole authorized replacement."""
import csv,datetime,fcntl,hashlib,io,json,os,re,stat,subprocess,sys,tempfile,zipfile
from pathlib import Path,PurePosixPath
def read(p):return json.loads(p.read_bytes())

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,d):
    p.parent.mkdir(parents=True,exist_ok=True);q=p.with_suffix(p.suffix+'.tmp');q.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n');q.replace(p)
def zip_verified(dest,sources,memory,manifest,secrets,audit):
    # Resume verification of an already committed ZIP after a collector interruption.
    # Never overwrite it or build a second result for the same scope.
    if dest.exists():
        audit.mkdir(parents=True,exist_ok=True);extract=Path(tempfile.mkdtemp(prefix='mac-unzip-resume-',dir=str(audit)))
        saved=verify_extract(dest,extract,secrets)
        assert all(saved.get(k)==v for k,v in manifest.items())
        assert set(saved['files'])==set(sources)|set(memory)
        for rel,p in sources.items():assert saved['files'][rel]==sha(p),'Existing ZIP source changed: '+rel
        return {'archive':str(dest),'sha256':sha(dest),'bytes':dest.stat().st_size,'extracted_to':str(extract),'crc_passed':True,'all_member_hashes_verified':True,'credential_scan_passed':True,'manifest_files':len(saved['files']),'existing_committed_archive_reused':True}
    tmp=dest.with_suffix('.zip.tmp')
    if tmp.exists():
        # Preserve a partial file for audit; it is not an accepted result ZIP.
        audit.mkdir(parents=True,exist_ok=True);tmp.rename(audit/('interrupted-'+str(datetime.datetime.now().timestamp())+'.zip.partial'))
    manifest={**manifest,'files':{}}
    with zipfile.ZipFile(tmp,'w',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        for rel in sorted(set(sources)|set(memory)):
            path=PurePosixPath(rel);assert not path.is_absolute() and '..' not in path.parts
            assert path.name not in ('credentials.json','.env','id_rsa','id_ed25519')
            data=memory[rel] if rel in memory else sources[rel].read_bytes()
            assert not any(s in data for s in secrets),'Credential in member'
            if not rel.endswith('.zip'):
                assert not re.search(rb'\bsk-[A-Za-z0-9_-]{20,}\b',data),'Token-shaped member requires review'
                assert not re.search(rb'-----BEGIN (?:OPENSSH |RSA |EC )?PRIVATE KEY-----',data)
            info=zipfile.ZipInfo(rel);info.compress_type=zipfile.ZIP_DEFLATED;info.external_attr=((0o100755 if rel.endswith('/court') else 0o100644)<<16)
            z.writestr(info,data);manifest['files'][rel]=hashlib.sha256(data).hexdigest()
        z.writestr('DELIVERY_MANIFEST.json',json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
    audit.mkdir(parents=True,exist_ok=True);extract=Path(tempfile.mkdtemp(prefix='mac-unzip-',dir=str(audit)))
    verify_extract(tmp,extract,secrets)
    tmp.replace(dest);dest.chmod(0o644);digest=sha(dest);dest.with_suffix('.zip.sha256').write_text(digest+'  '+dest.name+'\n')
    return {'archive':str(dest),'sha256':digest,'bytes':dest.stat().st_size,'extracted_to':str(extract),'crc_passed':True,'all_member_hashes_verified':True,'credential_scan_passed':True,'manifest_files':len(manifest['files'])}
def verify_extract(archive,dest,secrets):
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None and len(z.namelist())==len(set(z.namelist()))
        manifest=json.loads(z.read('DELIVERY_MANIFEST.json'));files=manifest['files']
        assert set(z.namelist())==set(files)|{'DELIVERY_MANIFEST.json'}
        for item in z.infolist():
            p=PurePosixPath(item.filename);assert not p.is_absolute() and '..' not in p.parts and not stat.S_ISLNK(item.external_attr>>16)
            data=z.read(item.filename);assert not any(s in data for s in secrets)
            if item.filename in files:assert hashlib.sha256(data).hexdigest()==files[item.filename]
        z.extractall(str(dest))
    for rel,h in files.items():assert sha(dest/rel)==h
    return manifest
