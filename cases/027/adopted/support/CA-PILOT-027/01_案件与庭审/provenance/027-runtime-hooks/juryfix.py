"""Read the known short/long migration case_id schemas without modifying either tree.
Install in the new coordinator and its separate, verified native child only.
"""
from __future__ import annotations
import hashlib, json, re
from pathlib import Path
import jurybridge as jb

BRIDGE_SHA='e2db1b218d28b233a1de05231d6f2d5356e6d4b4b66f0b403dbf4b5751b18207'
HASH_RE=re.compile(r'[0-9a-f]{64}')

def _check(cond,field):
    if not cond:
        # No court content, request text, free-form reason or credentials in our diagnostics.
        raise jb.Blocked('jury provenance: '+field)

def _read(path,field):
    try:
        v=jb.read(path)
        _check(isinstance(v,dict),field)
        return v
    except (KeyError,ValueError,OSError,TypeError):raise jb.Blocked('jury provenance: '+field) from None

def _idhash(x):return isinstance(x,str) and HASH_RE.fullmatch(x) is not None

def _zero(x):return type(x) is int and x==0

def _signed_manifest(c,pack,case):
    expected=pack/'native'/c/jb.CASES[c]
    _check(case==expected and case.is_dir() and case==case.resolve(),'case_directory')
    release=_read(pack/'release.json','new_release_file')
    f=case/'world/manifest.json';rel=f.relative_to(pack).as_posix()
    try:trusted=release['files'][rel]
    except (KeyError,TypeError):raise jb.Blocked('jury provenance: signed_world_manifest_missing') from None
    _check(_idhash(trusted) and jb.sha(f)==trusted,'signed_world_manifest_digest')
    _check(_read(f,'world_manifest_json').get('case_id')=='CA-PILOT-'+c,'native_full_case_id')

def _bind(c,ancestors,pack,case):
    _check(c in jb.PINS and bool(ancestors),'case')
    parent,pin,_=ancestors[-1];new=jb.PINS[c].get(pin)
    for src,old,_ in ancestors:_check(jb.sha(src/'release.json')==old,'parent_release_digest')
    _check(new and jb.sha(pack/'release.json')==new,'new_release_digest')
    _signed_manifest(c,pack,case)
    r=_read(pack/'jury_migration.json','migration_json')
    # Never infer an archived path from the basename or substring. Production /srv/example-user
    # and a fully relocated project both need the original recorded parent to match.
    for k,expect in {'case':c,'new_release':new,'parent_release':pin,'source':str(parent),
                     'original_reason':jb.four.BLOCK[c]}.items():_check(r.get(k)==expect,k)
    _check(_zero(r.get('provider_calls')),'provider_calls')
    _check(r.get('transferred_grades') is False,'transferred_grades')
    for k in ('old_fingerprint','new_fingerprint'):_check(_idhash(r.get(k)),k)
    _check(r['old_fingerprint']!=r['new_fingerprint'],'distinct_fingerprints')
    # migrate() writes e.g. case_id="027" (summary/world use "CA-PILOT-027").
    # Previously recognized long-form receipts still require exact registration.
    ident=r.get('case_id');_check(ident in (c,'CA-PILOT-'+c),'receipt_case_id')
    fullwriter=(ident==c)
    expected_source=parent/'native'/c/jb.CASES[c]
    for k,expect in {'source_case':str(expected_source),'source_fingerprint':r['old_fingerprint']}.items():
        if fullwriter or k in r:_check(r.get(k)==expect,k)
    if fullwriter or 'model_calls' in r:_check(_zero(r.get('model_calls')),'model_calls')
    if len(ancestors)>1:jb.plain(parent/'migration_027.json')
    return 'writer_short_id' if fullwriter else 'registered_full_id'

def install():
    """Keep all native stop/lock, juror, custody and grading checks; replace its ID reader only."""
    if jb.bind is _bind:return
    spec=jb.__spec__; raw=spec.loader.get_data(spec.origin)
    _check(hashlib.sha256(raw).hexdigest()==BRIDGE_SHA and jb.bind.__module__==jb.__name__,'unexpected_base_jurybridge')
    jb.bind=_bind

def diagnose(home,c):
    """No writing, credentials or model calls. Identifies exactly which validation field failed."""
    ret={'case':c,'model_calls':0,'modified':False}
    try:
        install();_,anc,pack,case=jb.paths(Path(home),c)
        ret.update(receipt=str(pack/'jury_migration.json'),schema=_bind(c,anc,pack,case))
        obs=jb.inspect(home,c)
        ret.update(provenance='verified',state=obs.get('state'),reason=obs.get('reason'))
    except (KeyError,TypeError,ValueError,OSError,AttributeError) as e:
        ret.update(provenance='unverified',state='blocked',reason=str(e) if isinstance(e,jb.Blocked) else type(e).__name__)
    return ret
