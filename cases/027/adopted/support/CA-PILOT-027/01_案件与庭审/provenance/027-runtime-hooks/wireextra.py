"""Transport-only repair for eight pinned native workers. Install once in the worker process.

A native cache hit is upstream of this hook. For an oversized miss, preserve the
original request/hash, add private, exact source/wire evidence, and pass only the
encoded input string to the native Codex path. No alternate transport or model.
"""
from __future__ import annotations
import gzip
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

import codecloop as codec

# Ready releases are selected and verified by the per-branch owner; verify the
# actual source identity and transport implementation again before attaching.
NAMES = {'021_Nelson':'021','022_Riccardi':'022','023_Sutton_Jackson':'023',
         '024_Andersen':'024','027_Chiu':'027','028_Bannon':'028',
         '032_Matthews':'032','CA-PILOT-033':'033'}
PINS = {'llm':'5bd6575e3dadfda883791eae70fbe066f65f9fbafad22e3a4493767ffc1fff49',
        'codex_transport':'5cb5e3398804f3d156514d9bbdf1388a2e0edbabb0d5f2f8fadf09d849467457'}
PROTOCOL='native-codex-length-repair-1'
AREA='wire_input_repair_v1'
LIMIT=1048576

def canon(x):
    return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False)

def sha(b):
    return hashlib.sha256(b).hexdigest()

def h(s):
    return sha(s.encode('utf-8'))

class WireError(RuntimeError):
    # Neither code belongs to a retry class in the pinned native backend.
    def __init__(self,code,message,usage=None):
        super().__init__(code+': '+message)
        self.code=code
        self.usage=usage

def need(val,message):
    if not val: raise WireError('input_repair_integrity',message)

def local(fn,*args,**kwargs):
    # A malformed local receipt is not an invalid provider response: the native
    # backend normally retries JSONDecodeError. Fail shut without misclassifying it.
    try:return fn(*args,**kwargs)
    except (WireError,codec.SizeLimit):raise
    except (OSError,ValueError,KeyError,TypeError,RecursionError) as exc:
        raise WireError('input_repair_integrity','Local '+fn.__name__+' failed ('+type(exc).__name__+'); no further dispatch') from None

def write_once(path,data):
    """Atomically create immutable evidence or confirm identical existing contents."""
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    need(path==path.resolve(),'unexpected audit path redirection')
    if path.exists():
        need(path.is_file() and path.read_bytes()==data,'changed audit object: '+path.name)
        return
    with tempfile.NamedTemporaryFile(prefix='.wire-',dir=path.parent,delete=False) as f:
        tmp=Path(f.name)
        try:
            f.write(data);f.flush();os.fsync(f.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True);raise
    try:
        try:os.link(tmp,path)
        except FileExistsError:need(path.is_file() and not path.is_symlink() and path.read_bytes()==data,'audit object changed')
    finally:tmp.unlink(missing_ok=True)

def save_json(path,data):
    local(write_once,path,(canon(data)+'\n').encode('utf-8'))

def read_json(path):
    need(path==path.resolve(),'unexpected redirected request evidence')
    obj=local(json.loads,local(path.read_bytes))
    need(isinstance(obj,dict),'invalid local JSON object: '+path.name)
    return obj

def save_text(area,s):
    """Native-role text stays in a private per-run directory, never a shared dictionary."""
    raw=s.encode('utf-8');name=sha(raw)
    path=area/'objects'/(name+'.txt.gz')
    if path.exists():
        need(path==path.resolve() and gzip.decompress(path.read_bytes())==raw,'changed evidence object '+name)
    else:
        write_once(path,gzip.compress(raw,compresslevel=5,mtime=0))
    return 'objects/'+path.name

def native_hash(backend,slot,body):
    return h(canon(dict(transport=backend.transport,endpoint=backend.base,slot=slot,body=body)))

def size_proof(exc):
    """Only error diagnostics from the native CLI; never scan a prompt or a successful message."""
    code=getattr(exc,'code','')
    if code not in ('codex_process_failed','codex_execution_failed','codex_request_failed'):return None
    ev=getattr(exc,'evidence',None)
    if not isinstance(ev,dict):return None
    entries=[]
    for e in ev.get('native_events') or []:
        if isinstance(e,dict) and e.get('type') in ('error','turn.failed'):
            entries.append(e)
    diags=[ev.get('stderr_tail',''),*entries]
    # Messages may contain escaped JSON data inside a native error object.
    for d in diags:
        if isinstance(d,dict):
            for key in ('message','error','data'):
                if isinstance(d.get(key),(str,dict)):diags.append(d[key])
            d=canon(d)
        if not isinstance(d,str):continue
        s=d.replace('\\"','"')
        code_match=re.search(r'''["'](?:input_error_code|code)["']\s*:\s*["']input_too_large["']''',s,re.I)
        limit_match=re.search(r'\binput exceeds the maximum length of ([0-9]{1,16}) characters\b',s,re.I)
        if not (code_match or limit_match):continue
        def num(key):
            m=re.search(r'["\']'+key+r'["\']\s*:\s*(\d{1,16})\b',s)
            return int(m[1]) if m else None
        return {'native_error_code':code,'diagnostic_sha256':h(s),'input_error_code':'input_too_large',
                'max_chars':num('max_chars') or (int(limit_match[1]) if limit_match else None),
                'actual_chars':num('actual_chars')}
    return None

def install_hook(rt:Path,case:Path):
    """Bind a single pinned native engine to its selected case; return cleanup for tests."""
    rt,case=Path(rt).absolute(),Path(case).absolute()
    need(rt==rt.resolve() and case==case.resolve() and case.parent==rt and case.name in NAMES,
         'unsupported native runtime/case')
    cid=NAMES[case.name]
    identity=case/('world/manifest.json' if cid in {'027','028','032','033'} else 'case.json')
    need(read_json(identity).get('case_id')=='CA-PILOT-'+cid,'incorrect native case ID')
    for name,pin in PINS.items():
        p=rt/'engine'/(name+'.py')
        need(p==p.resolve() and sha(p.read_bytes())==pin,'unrecognized native '+name)
    sys.path.insert(0,str(rt))
    llm=importlib.import_module('engine.llm')
    cli=importlib.import_module('engine.codex_transport')
    for name,mod in (('llm',llm),('codex_transport',cli)):
        need(Path(mod.__file__).resolve()==rt/'engine'/(name+'.py'),'another native runtime was already loaded')
    cls=llm.ResponsesBackend
    need(not hasattr(cls,'_length_repair_case'),'a wire repair is already attached to this interpreter')
    send=cls._request
    call=cls.call
    class InputLengthPause(llm.StopRequested):
        # Native scoring swallows ordinary BackendError as a pending grade and
        # would proceed to a second provider/run. Reuse its explicit stop path
        # only after the native call has persisted the failed attempt and usage.
        def __init__(self,err):
            RuntimeError.__init__(self,str(err)); self.code=err.code
    def guarded_call(self,*args,**kwargs):
        try:return call(self,*args,**kwargs)
        except llm.BackendError as exc:
            if exc.code in ('input_irreducible','input_too_large_terminal','input_repair_integrity'):
                raise InputLengthPause(exc) from None
            raise
    def request(self,body):
        if self.transport!='codex_cli' or self.provider!='packy':
            return send(self,body)
        run=Path(self.ledger.run_dir).absolute()
        if run.parent!=case/'runs':return send(self,body)
        need(run.resolve()==run and run.is_dir(),'selected run directory redirection')
        # The court ledger is case-level; the grader ledger is inside its run.
        ledger=Path(self.ledger.path).absolute()
        need(ledger.resolve()==ledger and ledger in (case/'usage_ledger.jsonl',run/'quality_usage_ledger.jsonl'),
             'unrecognized ledger for selected native run')
        inflight=read_json(run/'inflight_request.json')
        key=inflight.get('request_hash')
        need(isinstance(key,str) and re.fullmatch('[0-9a-f]{64}',key)
             and key==native_hash(self,inflight.get('slot'),body)
             and inflight.get('provider')==self.provider and inflight.get('model')==self.model==body.get('model')
             and isinstance(inflight.get('role'),str) and isinstance(inflight.get('slot'),str),
             'native reservation does not match request')
        source=body['input'];area=run/AREA
        need(area==area.resolve(),'redirected transport audit directory')
        marker=area/'terminal'/(key+'.json')
        if marker.exists():
            rec=read_json(marker)
            need(rec.get('protocol')==PROTOCOL and rec.get('request_hash')==key and rec.get('case')==cid
                 and rec.get('source_input_sha256')==h(source) and rec.get('code') in ('input_irreducible','input_too_large_terminal'),
                 'terminal marker does not match native request')
            raise WireError(rec['code'],'Previously held this exact request. No dispatch. See '+str(marker.relative_to(run)))
        def base():
            return dict(protocol=PROTOCOL,case=cid,run=run.name,role=inflight['role'],slot=inflight['slot'],
                        model=self.model,provider=self.provider,transport=self.transport,request_hash=key,
                        endpoint_sha256=h(self.base),source_input_sha256=h(source),source_body_sha256=h(canon(body)),
                        unchanged_fields_sha256=h(canon({k:v for k,v in body.items() if k!='input'})),
                        output_schema_sha256=h(canon(body['text'])),instructions_sha256=h(body['instructions']))
        def receipt(wire,codec_receipt):
            unchanged=canon({k:v for k,v in body.items() if k!='input'})
            rec={**base(),'source':local(save_text,area,source),'unchanged_fields':local(save_text,area,unchanged),'codec':codec_receipt,
                 'wire':local(save_text,area,wire),'wire_input_sha256':h(wire),'wire_body_sha256':h(canon({**body,'input':wire})),
                 'wire_request_hash':native_hash(self,inflight['slot'],{**body,'input':wire}),
                 'native_cache_key_basis':'original-request','cli_limit':LIMIT}
            save_json(area/'receipts'/(key+'.json'),rec)
            return rec
        def hold(code,details,text,usage=None):
            unchanged=canon({k:v for k,v in body.items() if k!='input'})
            rec={**base(),'code':code,'source':local(save_text,area,source),'unchanged_fields':local(save_text,area,unchanged),
                 'native_cli_invoked_by_this_attempt':code=='input_too_large_terminal',
                 'wire_input_sha256':details.get('wire_input_sha256'),'details':details}
            save_json(marker,rec)
            raise WireError(code,text+'; see '+str(marker.relative_to(run)),usage) from None
        rec=None
        if codec.fits(source,LIMIT):
            wire=source
        else:
            try:wire,cr=local(codec.encode,source,LIMIT)
            except codec.SizeLimit as e:
                hold('input_irreducible',e.details,'Complete input cannot fit the native Codex limit; no dispatch')
            need(wire!=source and codec.fits(wire,LIMIT) and local(codec.decode,wire,mode=cr['mode'])==source,
                 'wire does not match original role-visible input or length bound')
            rec=receipt(wire,cr)
            print(f'[input repair] {cid}/{run.name} {inflight["role"]} {inflight["slot"]} | {len(source)} -> {len(wire)} chars | {key[:12]}',flush=True)
        try:
            payload=send(self,body if wire==source else {**body,'input':wire})
        except Exception as exc:
            diagnostic=size_proof(exc)
            if diagnostic is None:raise
            if rec is None:
                _,cr=codec.encode(source,LIMIT)
                rec=receipt(wire,cr)
            hold('input_too_large_terminal',{**diagnostic,'wire_input_sha256':rec['wire_input_sha256']},
                 'Native Codex still rejected the wire length; identical wire will not be resubmitted',getattr(exc,'usage',None))
        if rec is not None and isinstance(payload,dict):
            # The native model_io, response cache and accepted reply all carry the binding.
            # Do not invent provider usage/identity, and do not accept/validate here.
            ev=payload.get('_transport_evidence')
            need(isinstance(ev,dict),'encoded response lacks native Codex provenance')
            return {**payload,'_transport_evidence':{**ev,'input_length_repair':{
                'protocol':PROTOCOL,'request_hash':key,'source_input_sha256':rec['source_input_sha256'],
                'wire_input_sha256':rec['wire_input_sha256'],'wire_body_sha256':rec['wire_body_sha256'],
                'receipt':str(Path(AREA)/'receipts'/(key+'.json')),'receipt_sha256':h(canon(rec)+'\n')}}}
        return payload
    cls._request=request
    cls.call=guarded_call
    cls._length_repair_case=case
    def restore():
        need(cls._request is request and cls.call is guarded_call,'another hook superseded this worker')
        cls._request=send
        cls.call=call
        del cls._length_repair_case
    return restore
