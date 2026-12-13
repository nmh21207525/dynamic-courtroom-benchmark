#!/usr/bin/env python3
"""Resume 025 (v4 only), using reversible structured text for oversized Codex inputs.
--check is read-only. --run resumes in the background; never writes native source or case data.
"""
from __future__ import annotations
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_025_RUNTIME='/srv/example-user/court_hub_fixed4_v4/runtimes/registered'
CASE025_BASE='f1a09fd0a7547c3aa701159d18977363d4f9d5b2436d6c000f8d9c6117e51a7b'
CASE025_PREFIX='0806dd4ac5cd'
CASE025_SLOT='step-2/48'
CASE025_PROTOCOL='025-reversible-codex-input-v1'
CASE025_FILE='resume_025_input_v1.py'
SELF_025=Path(__file__).resolve()

def _025_check(value,msg):
    if not value: raise RuntimeError(msg)

def _025_read_path(p):
    return json.loads(p.read_bytes())

def _025_digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def _025_bind(runtime):
    runtime=runtime.resolve()
    _025_check((runtime/'run_case.py').is_file(),'未找到四轮工程的 run_case.py。')
    sys.dont_write_bytecode=True
    sys.path.insert(0,str(runtime))
    import run_case as native
    case=native.resolve_case('025').resolve()
    _025_check(native.ROOT.resolve()==runtime and case==runtime/'025_Sahlolbei','025 路径与 v4 工程不符。')
    _025_check(native.content_fingerprint(case,'codex_cli')[0]==CASE025_BASE,'工程、025 题面、配置或评分标准的指纹与发布的 v4 不同；未恢复。')
    return native,case

def _025_trigger(case):
    matches=[]
    for path in sorted((case/'runs').glob('*/call_attempts.jsonl')):
        records=[]
        with path.open('r',encoding='utf-8') as f:
            for line in f:
                if CASE025_PREFIX not in line:continue
                row=json.loads(line)
                if not str(row.get('request_hash','')).startswith(CASE025_PREFIX):continue
                d=str(row.get('detail',''))
                if (row.get('slot')==CASE025_SLOT and row.get('role')=='R_DEFENSE' and
                    row.get('provider')=='packy' and row.get('model')=='gpt-5.6-sol' and
                    row.get('transport')=='codex_cli' and row.get('ok') is False and
                    row.get('request_state_advanced') is False and 'input_too_large' in d and
                    '1048576' in d and '1063284' in d):
                    records.append(row)
        if records:
            hashes={r['request_hash'] for r in records}
            _025_check(len(hashes)==1,'故障请求前缀不唯一；未恢复。')
            h=hashes.pop()
            _025_check(isinstance(h,str) and re.fullmatch('[0-9a-f]{64}',h),'故障请求编号格式异常。')
            matches.append((path.parent.resolve(),h,len(records)))
    _025_check(len(matches)==1,'未找到唯一匹配的 025 / step-2/48 超长失败凭据；不停止进程、不启动模型。')
    run,h,n=matches[0]
    c=_025_read_path(run/'run_config.json')
    _025_check(c.get('case')=='025_Sahlolbei' and c.get('transport')=='codex_cli' and c.get('mock') is False
               and c.get('candidate')=='packy' and c.get('profile') is None and run.name in ('gpt_r1','gpt_r2')
               and c.get('execution_protocol')=='fixed-four-round-v1' and c.get('content_fingerprint')==CASE025_BASE,
               '原调用没有匹配到 025 的正式 GPT 轨迹/协议/环境。')
    return run,h,n

def _025_verify(native,case):
    run,h,n=_025_trigger(case)
    audit=case/'input_recovery_v1'; mp=audit/'manifest.json'; copy=audit/CASE025_FILE
    mf={'case':case.name,'protocol':CASE025_PROTOCOL,'runtime_fingerprint':CASE025_BASE,
        'initial_native_request':h,'initial_run':run.name,'initial_slot':CASE025_SLOT,
        'launcher_sha256':_025_digest(SELF_025),'scope':'025, Codex inputs only. Preserve native roles, rubric, action/response validation and successful cached results.',
        'comparability':'Transport representation changes only where required; a different wire serialization can change tokenization and model behavior. Report this protocol with results.'}
    if mp.exists():
        _025_check(_025_read_path(mp)==mf and copy.is_file() and _025_digest(copy)==mf['launcher_sha256'],
                   '已留档的 025 输入恢复协议与当前脚本不符；保留原文件。')
    else:
        _025_check(not (run/'call_cache'/(h+'.json')).exists(),'旧请求已有成功回复；无需接管该故障。')
        s=run/'summary.json'
        if s.is_file():
            _025_check(_025_read_path(s).get('status')!='completed','该场庭审已经完成，不再接管。')
    lf=case/'launch.json'
    if lf.exists():
        l=_025_read_path(lf)
        _025_check(l.get('mock') is False and l.get('transport')=='codex_cli','上次启动记录的协议、传输或 mock 状态不符。')
    return run,h,n,mf

def _025_alive(native,case):
    p=case/'active.json'
    if not p.exists():return None
    a=_025_read_path(p)
    return a.get('pid') if a.get('status')=='running' and isinstance(a.get('pid'),int) and a['pid']>1 and native.process_alive(a['pid']) else None

def _025_try_runlock(native,case,stack):
    try: stack.enter_context(native.lock(case));return True
    except RuntimeError as e:
        if 'already running' not in str(e):raise
        return False

def _025_safe_takeover(native,case,run,h,stack,audit):
    if _025_try_runlock(native,case,stack):return True
    pid=_025_alive(native,case)
    launches=audit/'launches.jsonl'
    if launches.exists() and pid is not None:
        prev=[json.loads(s) for s in launches.read_text().splitlines() if s.strip()]
        if any(x.get('pid')==pid and x.get('protocol')==CASE025_PROTOCOL for x in prev):
            print(f'[已在运行] 025 PID={pid}；未重复启动。',flush=True);return False
    def is_anchor(p):
        if not p.is_file():return False
        m=_025_read_path(p)
        return (m.get('request_hash')==h and m.get('slot')==CASE025_SLOT and
                m.get('role')=='R_DEFENSE' and m.get('model')=='gpt-5.6-sol')
    pending=run/'retry_state.json'; in_flight=run/'inflight_request.json'
    _025_check(pid is not None and not (run/'call_cache'/(h+'.json')).exists() and
               ((is_anchor(in_flight) if in_flight.is_file() else is_anchor(pending))),
               '025 当前活动请求不再是已诊断的重试；不停止活动进程。先用 status 查看。')
    flag=case/'STOP_REQUESTED.json'
    if not flag.exists():
        native.llm.atomic(flag,{'requested_at':time.time(),'reason':'isolated confirmed 025 input_too_large loop','request_hash':h})
    print('[安全暂停] 已仅向 025 发出原生停止请求，等待旧进程保存完整步骤。',flush=True)
    until=time.monotonic()+120
    while time.monotonic()<until:
        if _025_try_runlock(native,case,stack):return True
        time.sleep(0.5)
    raise RuntimeError('025 尚未释放运行锁，未启动第二个进程。稍后查看 status，active=false 后执行相同 --run 命令。')

def _025_main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--runtime',type=Path,default=Path(DEFAULT_025_RUNTIME))
    g=ap.add_mutually_exclusive_group()
    g.add_argument('--check',action='store_true',help='只核对原始指纹与失败记录；默认行为。')
    g.add_argument('--run',action='store_true',help='仅接管已核实、仍在重试的 025，离线核对后后台续跑。')
    g.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    a=ap.parse_args(); native,case=_025_bind(a.runtime)
    run,h,n,mf=_025_verify(native,case)
    audit=case/'input_recovery_v1'
    if not a.worker:print(f'[核对通过] 025/{run.name}，{CASE025_SLOT}，请求 {h[:12]}，匹配 {n} 条超长失败记录。',flush=True)
    if a.worker:
        _025_check((audit/'manifest.json').is_file() and SELF_025==(audit/CASE025_FILE).resolve(),'后台入口必须从其专属留档副本启动。')
        install_025_hook(native,case,run,h)
        print('[025 input recovery] '+CASE025_PROTOCOL+'；超长输入按可逆编码发送；保留已有记录。',flush=True)
        return native.main(['resume','--case','025','--transport','codex_cli','--foreground'])
    if not a.run:return
    os.umask(0o077)
    with (case/'.launch.lock').open('a') as gate:
        try:fcntl.flock(gate,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('025 正在启动，未重复执行。')
        with contextlib.ExitStack() as held:
            if not _025_safe_takeover(native,case,run,h,held,audit):return
            # At this point the old native worker is fully stopped and the checkpoint has settled.
            run2,h2,n2,mf2=_025_verify(native,case)
            _025_check(run2==run and h==h2 and mf==mf2,'旧进程退出时原始运行标识发生变化，未恢复。')
            native.keys(False)
            audit.mkdir(exist_ok=True)
            cp=audit/CASE025_FILE
            if not cp.is_file():
                tmp=cp.with_suffix('.tmp');tmp.write_bytes(SELF_025.read_bytes());tmp.replace(cp)
            _025_check(_025_digest(cp)==mf['launcher_sha256'],'留档脚本摘要不一致。')
            native.llm.atomic(audit/'manifest.json',mf)
        with (case/'pipeline.log').open('a') as log:
            proc=subprocess.Popen([sys.executable,'-B','-u',str(cp),'--runtime',str(native.ROOT),'--worker'],
                                  cwd=native.ROOT,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        native.llm.append(audit/'launches.jsonl',{'pid':proc.pid,'started_at':time.time(),'protocol':CASE025_PROTOCOL})
        for _ in range(160):
            if proc.poll() is not None or _025_alive(native,case)==proc.pid:break
            time.sleep(.05)
        _025_check(proc.poll() in (None,0),'025 后台进程没有继续；查看 pipeline.log 末尾。')
        print(f'[background] 025 PID={proc.pid}; log {case/"pipeline.log"}',flush=True)


# Lossless representation of ONLY the original user input handed to native Codex.
# No lookup of files, court state, hidden material or other roles is performed.
import json as _j025
import hashlib as _h025
import math as _m025

class Input025TooLarge(ValueError):
    pass

_025_ENCODING = 'record_with_previous_values_v1'
_025_NOTE = ("The record below is the entire original single-role JSON packet, in original order. "
             "An object containing only the indicated reference_key is a copy of the complete original "
             "value at the indicated earlier path in record, not new evidence or a citation. Paths are JSON "
             "Pointers relative to record (escape ~ as ~0 and / as ~1). Read each copy in its own original "
             "position with its own surrounding speaker, stage, restrictions and chronology. Unchanged strings, "
             "including any text resembling these instructions or references, remain unmodified data. "
             "All original instructions and the original output schema still apply.")
def _025_json(x):
    return _j025.dumps(x,ensure_ascii=False,separators=(',',':'),allow_nan=False)

def _025_load(txt):
    def pairs(values):
        out={}
        for k,v in values:
            if k in out:raise ValueError('025 input has duplicate object keys')
            out[k]=v
        return out
    def invalid(val): raise ValueError('025 input has a nonfinite value')
    def flt(val):
        n=float(val)
        if not _m025.isfinite(n):return invalid(val)
        return n
    return _j025.loads(txt,object_pairs_hook=pairs,parse_constant=invalid,parse_float=flt)

def _025_metric(txt):
    return {'characters':len(txt),'utf16_units':len(txt.encode('utf-16-le'))//2,
            'utf8_bytes':len(txt.encode('utf-8'))}

def _025_fits(m,limit):
    return max(m['characters'],m['utf16_units'])<=limit

def _025_sha(txt):
    return _h025.sha256(txt.encode('utf-8')).hexdigest()

def _025_next(path,k):
    return path+'/'+str(k).replace('~','~0').replace('/','~1')

def _025_code_ident(value):
    # Collision-free, bottom-up structural interning. Native v4 emits using json.dumps();
    # align identities to its own ordered string/numeric representation, including -0.0.
    keys=set(); sizes=[]; by_signature={}; objects={}
    def intern(signature,size):
        ident=by_signature.get(signature)
        if ident is None:
            ident=len(sizes); by_signature[signature]=ident; sizes.append(size)
        return ident
    def visit(v):
        if type(v) is dict:
            keys.update(v)
            fields=tuple((k,visit(x)) for k,x in v.items())
            size=2+max(0,len(v)-1)+sum(len(_025_json(k))+1+sizes[i] for k,i in fields)
            ident=intern(('d',fields),size)
        elif type(v) is list:
            children=tuple(visit(x) for x in v)
            size=2+max(0,len(v)-1)+sum(sizes[i] for i in children)
            ident=intern(('l',children),size)
        else:
            s=_025_json(v);ident=intern(('s',s),len(s))
        objects[id(v)]=ident
        return ident
    visit(value)
    return keys,sizes,objects

def _025_pack(v):
    keys,sizes,objects=_025_code_ident(v)
    marker='$same_as'
    while marker in keys:marker+='_'
    first={}; count=0
    def visit(x,path):
        nonlocal count
        ix=objects[id(x)]
        # Save only sizeable items; strings and nested objects are retained verbatim
        # at their first visible position. No out-of-band dictionaries or IDs.
        if sizes[ix]>=48:
            if ix in first:
                ref={marker:first[ix]}
                if len(_025_json(ref))<sizes[ix]:
                    count+=1;return ref
            else:
                first[ix]=path
        if type(x) is dict:return {k:visit(y,_025_next(path,k)) for k,y in x.items()}
        if type(x) is list:return [visit(y,_025_next(path,i)) for i,y in enumerate(x)]
        return x
    record=visit(v,'')
    return {'encoding':_025_ENCODING,'how_to_read':_025_NOTE,'reference_key':marker,'record':record}, count

def decode_025_input(text,mode):
    x=_025_load(text)
    if mode in ('native','json_minified'):return x
    if (mode!=_025_ENCODING or type(x) is not dict or list(x)!=['encoding','how_to_read','reference_key','record']
            or x['encoding']!=_025_ENCODING or x['how_to_read']!=_025_NOTE
            or not isinstance(x['reference_key'],str) or x['reference_key'].rstrip('_')!='$same_as'):
        raise ValueError('025 unrecognized lossless prompt envelope')
    marker=x['reference_key'];seen={}
    def expand(v,path):
        if type(v) is dict:
            if marker in v:
                if len(v)!=1 or type(v[marker]) is not str or v[marker] not in seen:
                    raise ValueError('025 invalid or forward reference')
                return seen[v[marker]]
            result={k:expand(child,_025_next(path,k)) for k,child in v.items()}
        elif type(v) is list:
            result=[expand(child,_025_next(path,i)) for i,child in enumerate(v)]
        else:result=v
        # Only completed, materialized records can serve as targets; no cycles.
        seen[path]=result
        return result
    return expand(x['record'],'')

def encode_025_input(text,limit=1048576):
    """Return (wire JSON text, auditable metadata). Reject unrepresentable input offline.
    Point and UTF-16 lengths count the entire native stdin INCLUDING codec envelope.
    Native transport puts instructions and --output-schema into separate files.
    The source is the output of json.dumps(context, ensure_ascii=False) in case025.
    """
    if not isinstance(text,str) or type(limit) is not int or limit<=0:
        raise ValueError('025 codec expects one text packet and a positive character cap')
    before=_025_metric(text)
    meta={'mode':'native','limit':limit,'before':before,'after':before,
          'source_input_sha256':_025_sha(text),'wire_input_sha256':_025_sha(text),'references':0}
    if _025_fits(before,limit):return text,meta
    source=_025_load(text)
    if type(source) is not dict:raise ValueError('025 original request must be a JSON object')
    mini=_025_json(source)
    # Restrict to actual v4 serializer (or already-minified v4 JSON); refuses custom
    # numeric spellings such as long arbitrary-precision decimals instead of rounding.
    if text!=mini and text!=_j025.dumps(source,ensure_ascii=False,allow_nan=False):
        raise ValueError('025 oversized packet does not match native ordered JSON serialization')
    mini_m=_025_metric(mini); count=0
    if _025_fits(mini_m,limit):
        wire=mini;after=mini_m;mode='json_minified'
    else:
        envelope,count=_025_pack(source)
        wire=_025_json(envelope);after=_025_metric(wire);mode=_025_ENCODING
        if not count or not _025_fits(after,limit):
            raise Input025TooLarge('025 complete lossless input still exceeds CLI cap; no truncation and no request: '
                +_025_json({'limit':limit,'native':before,'minified':mini_m,'with_references':after}))
    if _025_json(decode_025_input(wire,mode))!=mini:
        raise ValueError('025 representation did not reconstruct all keys in order, values, types and original text')
    return wire,dict(meta,mode=mode,after=after,references=count,
               original_record_sha256=_025_sha(mini),wire_input_sha256=_025_sha(wire),
               ordered_roundtrip_verified=True)


# Scoped request adapter. No remote request, cache or disk layout of the original
# backend is emulated: it receives the actual wire body and computes its own key.
def install_025_hook(native,case,anchor_run,trigger_hash):
    import gzip, hashlib, json, os, re
    from pathlib import Path
    from engine import llm
    C=llm.ResponsesBackend
    if getattr(C,'_input025_active',False): raise RuntimeError('025 input guard already installed')
    case=Path(case).resolve(); anchor_run=Path(anchor_run).resolve()
    if case.name!='025_Sahlolbei' or anchor_run.parent!=case/'runs' or not re.fullmatch('[0-9a-f]{64}',trigger_hash):
        raise ValueError('025 recovery anchor mismatch')
    original=C.call; retry_orig=C._retry_kind
    def fail(message):
        raise llm.BackendError('input025_guard',message)
    def rows(path):
        if path.exists():
            with path.open('r',encoding='utf-8') as stream:
                for s in stream:
                    if s.strip(): yield json.loads(s)
    def prior_successes(run):
        # Cache only the compact per-call metadata: never retain historic prompts in memory.
        path=run/'call_attempts.jsonl'; m={}
        for rec in rows(path):
            if rec.get('ok') is True:
                m.setdefault(rec['slot'],set()).add(rec['request_hash'])
        return m
    by_run={}
    io_indices={}
    def read_io(run,key):
        # Lazily index byte offsets. Index construction has bounded memory (one line);
        # subsequent recoveries do not rescan many megabytes per successful slot.
        path=run/'model_io.jsonl'
        if not path.is_file():return None
        size=path.stat().st_size
        offset,indices=io_indices.get(run,(0,{}))
        if offset>size:fail('native response log shrank during replay')
        with path.open('rb') as f:
            f.seek(offset)
            while f.tell()<size:
                start=f.tell();line=f.readline()
                if not line.strip():continue
                row=json.loads(line)
                if 'response' in row:indices.setdefault(row['request_hash'],[]).append(start)
            io_indices[run]=(f.tell(),indices)
            match=None
            for p in indices.get(key,[]):
                f.seek(p);rec=json.loads(f.readline())
                if match is not None and llm.canonical([rec.get('request'),rec.get('response')])!=llm.canonical([match.get('request'),match.get('response')]):
                    fail('conflicting logged payloads for a single request')
                match=rec
            return match
    def make_body(b,instr,txt,sch,sn):
        d={'model':b.model,'instructions':instr,'input':txt,'reasoning':{'effort':b.effort},
           'max_output_tokens':b.max_output_tokens}
        if b.store is False or b.transport=='codex_cli':d['store']=False
        if sch is not None:d['text']={'format':{'type':'json_schema','name':sn,'schema':sch,'strict':True}}
        return d
    def key_for(b,slot,body):
        return hashlib.sha256(llm.canonical(dict(transport=b.transport,endpoint=b.base,slot=slot,body=body)).encode('utf8')).hexdigest()
    def sem(s):
        # canonical JSON keeps booleans distinct from integers, preserves list order,
        # preserves every character of textual exhibits and refuses duplicate names.
        return llm.canonical(_025_load(s))
    def verify_old(b,run,slot,role,key,body):
        if re.fullmatch('[0-9a-f]{64}',key) is None:fail('invalid historic receipt key')
        p=run/'call_cache'/(key+'.json')
        if not p.is_file(): fail('historic successful reply lacks its native cache; not sampling again: '+slot)
        saved=json.loads(p.read_bytes());r=saved['record']; logged=read_io(run,key)
        if not (saved.get('request_hash')==key==r.get('request_hash') and r.get('ok') is True and r.get('role')==role
                and r.get('model')==b.model and r.get('provider')==b.provider and r.get('transport')==b.transport and r.get('slot')==slot):
            fail('wrong historic response attribution: '+slot)
        if logged is None:
            if key_for(b,slot,body)==key:
                return body # native cache-before-I/O crash recovery; SHA still binds the complete requested body
            fail('no original request to prove historical cache identity: '+slot)
        oldbody=logged['request']
        if not (logged.get('slot')==slot and logged.get('provider')==b.provider and logged.get('role')==role
               and key_for(b,slot,oldbody)==key and llm.canonical(saved['response'])==llm.canonical(logged.get('response'))
               and llm.canonical({**body,'input':oldbody['input']})==llm.canonical(oldbody)):
            fail('original receipt, model I/O or non-input fields differ: '+slot)
        return oldbody
    def reorder(v,t):
        if type(v) is dict and type(t) is dict:
            return {k:reorder(v[k],t.get(k)) for k in (*[k for k in t if k in v],*[k for k in v if k not in t])}
        if type(v) is list and type(t) is list:return [reorder(x,t[i] if i<len(t) else None) for i,x in enumerate(v)]
        return v
    def old_anchor_text(b,role,run,slot,body,known):
        # A failed CLI call often has no model_io payload. We may reconstruct its
        # byte order, but only the original WHOLE native request hash may prove it.
        if key_for(b,slot,body)==trigger_hash:return body['input']
        current=_025_load(body['input'])
        for k in sorted(known.get('step-2/47',())):
            old=read_io(run,k)
            if old and old.get('provider')==b.provider and old.get('role')==role and key_for(b,'step-2/47',old['request'])==k:
                try:template=_025_load(old['request']['input'])
                except ValueError:continue
                example=reorder(current,template)
                opts=[json.dumps(example,ensure_ascii=False),json.dumps(current,ensure_ascii=False,sort_keys=True)]
                for txt in opts:
                    if sem(txt)==sem(body['input']) and key_for(b,slot,{**body,'input':txt})==trigger_hash:
                        return txt
        fail('cannot reproduce original failed request byte-for-byte at step-2/48; no new call issued')
    def persist(run,key,meta,txt):
        fold=run/'input_recovery_v1';fold.mkdir(exist_ok=True)
        src=fold/(key+'.source.json.gz');info=fold/(key+'.json')
        if src.is_file():
            with gzip.open(src,'rt',encoding='utf8',newline='') as f:
                if f.read()!=txt:fail('source input sidecar mismatch for '+key[:12])
        else:
            tmp=src.with_suffix('.tmp')
            with tmp.open('wb') as dest:
                with gzip.GzipFile(filename='',fileobj=dest,mode='wb',mtime=0) as gz:gz.write(txt.encode('utf8'))
            os.replace(tmp,src)
        if info.is_file():
            if llm.canonical(json.loads(info.read_bytes()))!=llm.canonical(meta):fail('sidecar provenance changed for '+key[:12])
        else:llm.atomic(info,meta)
    def call(b,instructions,input_text,schema=None,schema_name='out',role='',tag=''):
        run=Path(b.ledger.run_dir).resolve()
        if (b.transport!='codex_cli' or b.provider!='packy' or Path(b.ledger.path).resolve().parent!=case
                or not run.is_relative_to(case/'runs') or schema is None):
            return original(b,instructions,input_text,schema,schema_name,role,tag)
        llm.check_stop(case)
        slot=f'{b.ledger.context}/{b.ledger.ordinal+1}'
        bd=make_body(b,instructions,input_text,schema,schema_name)
        if b.key in llm.canonical(bd): fail('credential_in_prompt')
        iscourt=(run.parent==case/'runs' and re.fullmatch(r'step-\d+/\d+',slot) is not None)
        # Preflight and plain-text operations are unaltered.
        if not iscourt and _025_fits(_025_metric(input_text),1048576):
            return original(b,instructions,input_text,schema,schema_name,role,tag)
        raw_hash=key_for(b,slot,bd)
        if run not in by_run:by_run[run]=prior_successes(run)
        known=by_run[run]
        existing=set(known.get(slot,())) if iscourt else set()
        is_anchor=run==anchor_run and slot=='step-2/48'
        historic_prefix=(run==anchor_run and b.ledger.context=='step-2' and b.ledger.ordinal+1<48)
        if (run/'call_cache'/(raw_hash+'.json')).exists():existing.add(raw_hash)
        if historic_prefix and not existing:fail('expected previously completed native slot; no resampling: '+slot)
        if len(existing)>1:fail('conflicting successes for one native slot; not selecting an answer: '+slot)
        if existing:
            k=next(iter(existing))
            side=run/'input_recovery_v1'/(k+'.json')
            if side.is_file():
                saved=json.loads(side.read_bytes())
                source=run/'input_recovery_v1'/(k+'.source.json.gz')
                with gzip.open(source,'rt',encoding='utf8',newline='') as s:src=s.read()
                if sem(src)!=sem(input_text):fail('changed native source context at previously encoded slot: '+slot)
                input_text=src;bd['input']=src;raw_hash=key_for(b,slot,bd)
            else:
                if is_anchor and k!=trigger_hash:fail('unexpected completed lawyer request at original length-limit slot')
                oldbody=verify_old(b,run,slot,role,k,bd)
                if oldbody['input']!=input_text and sem(oldbody['input'])!=sem(input_text):
                    fail('historical input has changed substantively at '+slot+'; no resampling')
                return original(b,instructions,oldbody['input'],schema,schema_name,role,tag)
        if is_anchor:
            if role!='R_DEFENSE' or b.model!='gpt-5.6-sol':fail('unexpected 025 role/model at anchored slot')
            input_text=old_anchor_text(b,role,run,slot,bd,known);bd['input']=input_text;raw_hash=key_for(b,slot,bd)
        wire,codec=encode_025_input(input_text)
        if codec['mode']=='native':
            if is_anchor or existing:fail('expected a verified, oversized request at '+slot)
            return original(b,instructions,input_text,schema,schema_name,role,tag)
        # Both the underlying original input and the exact new wire identity are
        # logged separately. The native model_io, ledger and cache will reference
        # the wire request that actually went to the transport.
        wirebody={**bd,'input':wire};wk=key_for(b,slot,wirebody)
        if existing and existing!={wk}:fail('known encoded request no longer rebuilds exactly: '+slot)
        if existing:verify_old(b,run,slot,role,wk,wirebody)
        manifest={'protocol':'025-reversible-codex-input-v1','case':case.name,
                  'run':run.relative_to(case).as_posix(),'slot':slot,'role':role,'tag':tag,'model':b.model,
                  'codec':codec,'native_source_request_hash':raw_hash,'wire_request_hash':wk,
                  'ledger_run_id':b.ledger.run_id,'source_file':wk+'.source.json.gz',
                  'wire_body_log':'../model_io.jsonl','encoding_changes_prompt_presentation':True}
        persist(run,wk,manifest,input_text)
        print(f'[025 input] {role} | {slot} | {codec["mode"]} | {codec["before"]["characters"]} -> {codec["after"]["characters"]} characters | source={raw_hash[:12]} wire={wk[:12]}',flush=True)
        result=original(b,instructions,wire,schema,schema_name,role,tag)
        if iscourt:known.setdefault(slot,set()).add(wk)
        return result
    def retry(b,error,detail):
        if b.transport=='codex_cli' and Path(b.ledger.path).resolve().parent==case:
            # Only trusted CLI error/diagnostic fields, never match prompt excerpts.
            if getattr(error,'code','') in ('codex_process_failed','codex_request_failed','codex_execution_failed'):
                ev=getattr(error,'evidence',None)
                diag=[detail]
                if isinstance(ev,dict):diag.append(ev.get('stderr_tail',''))
                for v in diag:
                    if isinstance(v,str) and ('input_too_large' in v or 'Input exceeds the maximum length of' in v):
                        return None
        return retry_orig(b,error,detail)
    C.call=call;C._retry_kind=retry;C._input025_active=True

if __name__=='__main__':
    try:
        _025_main()
    except (Exception, KeyboardInterrupt) as exc:
        try:
            from engine.llm import redact
            message=redact(exc or 'Interrupted')
        except ImportError:
            message=str(exc or 'Interrupted')
        print('[025 暂停] '+message, file=sys.stderr, flush=True)
        raise SystemExit(2)
