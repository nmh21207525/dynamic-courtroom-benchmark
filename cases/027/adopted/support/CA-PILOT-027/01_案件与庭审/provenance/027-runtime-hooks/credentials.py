"""Neutral live route checks and shared *new-session* refusal fence. Contains no keys.

A successful probe is a connectivity test, not provider permission. This module neither
clears historical provider decisions nor changes provider, model, prompts or case grants.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
import datetime, hashlib, http.client, json, os, re, secrets, stat, time, types, urllib.error

PACKY = "https://cf.api.fan/v1"
ARK = "https://ark.cn-beijing.volces.com/api/v3"
CLI = "legal_agent_codex_030/legal_court_agent/.tools/codex"
ADAPTER = "court_multiround_v1/casepacks/fixed3_022_024_recovery_r1/runtime/engine/codex_transport.py"
ADAPTER_SHA = "5cb5e3398804f3d156514d9bbdf1388a2e0edbabb0d5f2f8fadf09d849467457"
ROUTES = (("packy","gpt-5.6-sol"), ("packy","gpt-6.1-sol"), ("packy","gpt-6-sol"), ("ark","doubao-seed-evolving"))
LIMIT = 2_000_000
class CredentialError(RuntimeError):
    """Only fixed sanitized reasons and role names are used."""
    def __init__(self,category,provider=None,model=None,*,checks=()):
        self.category=category; self.provider=provider; self.model=model; self.checks=list(checks)
        super().__init__(": ".join(str(v) for v in (provider,model,category) if v))
def _text(d):
    if isinstance(d,str): return d
    if isinstance(d,list): return '\n'.join(_text(i) for i in d if isinstance(i,(dict,list,str)))
    if isinstance(d,dict):
        if d.get("category")=="cli_notice" or d.get("ok") is True: return ""
        pieces=[]
        for k in ("http_status","status_code","status","code"):
            if str(d.get(k)) in ("401","402","403"): pieces.append("HTTP "+str(d[k]))
        for k in ("error","reason","detail","message","status_message","error_code","code","diagnostics","error_type","stderr_tail","last_error","diagnostic","failure"):
            if k in d: pieces.append(_text(d[k]))
        return '\n'.join(pieces)
    return ""
def barrier(record):
    """Classify only a failure payload (never pass a raw court prompt or a status report)."""
    s=_text(record).casefold()
    if re.search(r'该令牌因内容违规已被停用|token (?:has been|was|is) disabled (?:for|due to) (?:a )?content policy violation',s):
        return "provider_token_policy_disabled"
    if re.search(r'content[_ ](?:policy[_ ]violation|filter(?:ed|ing)?)\b|content[_ ](?:safety[_ ]violation|policy[_ ]rejection)\b|sensitivecontentdetected|内容政策拒绝',s):
        return "provider_content_rejected"
    if re.search(r'用户额度不足|余额不足|剩余额度\s*[:：]\s*[＄$￥]?\s*-\d|insufficient[_ ](?:balance|quota|credit)|in.flight requests.{0,60}reserved.{0,60}balance|\b402 payment required\b|(?:status|http)[\s:_=/-]+402\b',s):
        return "provider_billing"
    if re.search(r'\b401 unauthorized\b|\b403 forbidden\b|(?:status|http)[\s:_=/-]+40[13]\b|\bauthentication_failed\b|\binvalid_api_key\b|\bpermission_denied\b|该令牌状态不可用',s):
        return "provider_auth_or_forbidden"
    return None
def _error_reason(e):
    ev=getattr(e,"evidence",None)
    material=[str(e),getattr(e,"diagnostic",None)]
    if isinstance(ev,dict):
        material.extend([ev.get("stderr_tail"),ev.get("diagnostics")])
        for evt in ev.get("native_events",[]) or []:
            if not isinstance(evt,dict): continue
            if evt.get("type") in ("turn.failed","error"): material.append(evt)
            elif isinstance(evt.get("item"),dict) and evt["item"].get("type")=="error": material.append(evt["item"])
    material.append({"code":getattr(e,"code",None)})
    return barrier(material)

def _read_as_regular(path,cap):
    flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK
    with os.fdopen(os.open(path,flags),"rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode): raise CredentialError("not_regular_adapter")
        b=f.read(cap+1)
    if len(b)>cap:raise CredentialError("oversized_adapter")
    return b
def _codex(home):
    src=Path(home)/ADAPTER; cli=Path(home)/CLI
    if src.resolve()!=src or not cli.is_file() or not os.access(cli,os.X_OK): raise CredentialError("native_024_transport_or_codex_missing")
    raw=_read_as_regular(src,LIMIT)
    if hashlib.sha256(raw).hexdigest()!=ADAPTER_SHA: raise CredentialError("native_024_transport_version_mismatch")
    # Execute the bytes just verified instead of looking up a second filesystem copy.
    module=types.ModuleType("_batchten_pinned_transport")
    module.__file__=str(src)
    exec(compile(raw,str(src),"exec"),module.__dict__)
    return module.CodexTransport(executable=str(cli),endpoint=PACKY+"/responses",timeout=180)
def _ark(body):
    # Same HTTPS endpoint, Responses JSON and authentication as the native Ark transport;
    # single POST, standard TLS verification, no redirects and no fallback endpoint.
    conn=http.client.HTTPSConnection("ark.cn-beijing.volces.com",timeout=180)
    try:
        wire=json.dumps(body,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode("utf-8")
        conn.request("POST","/api/v3/responses",body=wire,headers={"Authorization":"Bearer "+os.environ["ARK_API_KEY"],"Content-Type":"application/json","User-Agent":"maxloop-legal-benchmark/1.0"})
        resp=conn.getresponse(); raw=resp.read(LIMIT+1)
        if not 200<=resp.status<300:
            why=barrier([{"http_status":resp.status},raw[:65536].decode("utf-8","replace")]) or ("provider_http_"+str(resp.status))
            raise CredentialError(why)
        if len(raw)>LIMIT: raise CredentialError("unexpected_response_size")
        return json.loads(raw)
    finally:conn.close()
def _response_barrier(payload):
    # Structured fields only; legal arguments or quotations in ordinary output text
    # are never interpreted as the provider's decision.
    if not isinstance(payload,dict):return None
    if payload.get("error") is not None:
        reason=barrier(payload["error"])
        if reason:return reason
    if payload.get("status") in ("incomplete","failed","cancelled") and isinstance(payload.get("incomplete_details"),dict):
        reason=barrier(payload["incomplete_details"])
        if reason:return reason
    out=payload.get("output")
    if isinstance(out,list):
        for msg in out:
            if not isinstance(msg,dict) or msg.get("type")!="message" or not isinstance(msg.get("content"),list):continue
            if any(isinstance(block,dict) and block.get("type")=="refusal" for block in msg["content"]):return "provider_content_rejected"
    return None

def _body(model,nonce):
    schema={"type":"object","properties":{"text":{"type":"string","enum":[nonce]}},"required":["text"],"additionalProperties":False}
    return {"model":model,"instructions":"Return only the requested JSON object.","input":"Neutral connectivity check. Return "+json.dumps({"text":nonce})+".","reasoning":{"effort":"low" if model!="doubao-seed-evolving" else "medium"},"max_output_tokens":1024,"store":False,"text":{"format":{"type":"json_schema","name":"probe","strict":True,"schema":schema}}}
def _validate(payload,provider,model,nonce):
    if not isinstance(payload,dict):raise CredentialError("invalid_provider_reply")
    reason=_response_barrier(payload)
    if reason:raise CredentialError(reason)
    if payload.get("error") is not None:raise CredentialError("provider_error_envelope")
    if payload.get("status")!="completed":raise CredentialError("incomplete_probe")
    identity=payload.get("model")
    if (identity not in (None,"",model) and not (provider=="ark" and model=="doubao-seed-evolving" and identity==model+"-latest-version")) or (provider=="ark" and not identity):
        raise CredentialError("model_identity_not_validated")
    usage=payload.get("usage")
    if not isinstance(usage,dict) or any(type(usage.get(k)) is not int or usage[k]<0 for k in ("input_tokens","output_tokens")) or usage["output_tokens"]==0:
        raise CredentialError("unverified_call_usage")
    direct=payload.get("output_text"); parts=[]
    for item in payload.get("output",[]) or []:
        if not isinstance(item,dict) or item.get("type") not in ("reasoning","message"):
            raise CredentialError("unexpected_response_item")
        if item.get("type")=="message":
            if item.get("role","assistant")!="assistant":raise CredentialError("unexpected_response_role")
            for block in item.get("content",[]) or []:
                if not isinstance(block,dict) or block.get("type") not in ("output_text","text") or not isinstance(block.get("text"),str): raise CredentialError("unexpected_output_block")
                parts.append(block["text"])
    joined="".join(parts)
    if direct is not None and joined and direct!=joined:raise CredentialError("conflicting_probe_output")
    value=json.loads(direct if direct is not None else joined)
    if value!={"text":nonce}:raise CredentialError("probe_challenge_mismatch")
    return {"provider":provider,"requested_model":model,"reported_model":identity or None,"returned_expected_json":True,"usage":{k:usage[k] for k in ("input_tokens","output_tokens")},"status":"passed"}
def preflight(home,*,authorized_replacement:bool,before_route=None):
    """One fresh neutral challenge for each required model. Fail-fast; return no secrets.

    Set authorized_replacement only after the operator has confirmed the provider permits
    the replacement credential for the specific benchmark; no interactive prompt here.
    """
    if authorized_replacement is not True: raise CredentialError("provider_authorized_replacement_required")
    if any(not os.environ.get(k,"").strip() for k in ("PACKY_API_KEY","ARK_API_KEY")):raise CredentialError("both_provider_keys_required")
    if os.environ["PACKY_API_KEY"].strip()==os.environ["ARK_API_KEY"].strip():raise CredentialError("provider_keys_must_be_separate")
    for env,official in (("PACKY_BASE_URL",PACKY),("ARK_BASE_URL",ARK)):
        if env in os.environ and os.environ[env].rstrip("/")!=official:raise CredentialError("provider_endpoint_does_not_match_trial")
    checks=[];home=Path(home).resolve()
    try:cli=_codex(home)
    except CredentialError:raise
    except Exception:raise CredentialError("native_packy_adapter_not_ready") from None
    for provider,model in ROUTES:
        if before_route is not None and not before_route():raise CredentialError('operator_or_provider_hold',checks=checks)
        hold=os.environ.get("COURT_BATCH_INHIBIT")
        if hold and os.path.lexists(hold):raise CredentialError("operator_or_provider_hold",checks=checks)
        nonce="ok-"+secrets.token_hex(8);body=_body(model,nonce)
        print("[接口检查]",provider,model,"一次无案卷请求",flush=True)
        try:
            payload=cli.call(body) if provider=="packy" else _ark(body)
            result=_validate(payload,provider,model,nonce)
        except CredentialError as e:raise CredentialError(e.category,provider,model,checks=checks) from None
        except Exception as e:raise CredentialError(_error_reason(e) or "model_probe_inconclusive",provider,model,checks=checks) from None
        checks.append(result);print("[通过]",provider,model,flush=True)
    return {"status":"passed","scope":"fresh_neutral_connectivity_only","checks":checks}

def install_call_gate(native_llm, stop_path):
    """Same process ONLY. Keep first native error/usage evidence; stop before subsequent I/O.

    Any provider refusal/billing block opens one shared gate for ALL roles, leaving in-flight
    requests alone. Native caches are unaffected (no transport invocation on a cache hit).
    """
    path=Path(stop_path).absolute()
    if not path.parent.is_dir() or path.parent.resolve()!=path.parent:raise CredentialError("invalid_batch_gate_directory")
    cls=native_llm.ResponsesBackend; orig=cls._request
    if hasattr(orig,"_batch_auth_gate"):
        if orig._batch_auth_gate!=str(path):raise CredentialError("conflicting_batch_auth_gate")
        return
    local_block=[False]
    def publish(provider,category):
        local_block[0]=True
        try:fd=os.open(path, os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_WRONLY,0o600)
        except FileExistsError:
            # A manual stop may have raced a provider's refusal on a request already in flight.
            # Preserve both: the operator stop cannot be used to clear the provider's decision.
            try:fd=os.open(path.with_name(path.name+".provider"),os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_WRONLY,0o600)
            except FileExistsError:return
            except OSError:raise native_llm.BackendError("permission_denied","cannot record concurrent provider stop") from None
        except OSError:raise native_llm.BackendError("permission_denied","cannot publish provider stop; no automatic restart") from None
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            json.dump({"schema":"new-session-provider-hold-v1","provider":provider if provider in ("ark","packy") else "unknown","category":category,"utc":datetime.datetime.now(datetime.timezone.utc).isoformat()},f)
            f.flush();os.fsync(f.fileno())
    def gated(self,body):
        if local_block[0] or os.path.lexists(path):raise native_llm.BackendError("permission_denied","provider_hold_active; no new request sent")
        provider=getattr(self,"provider",None)
        if provider not in ("packy","ark") or self.base.rstrip("/")!=(PACKY if provider=="packy" else ARK) or self.transport!=("codex_cli" if provider=="packy" else "http"):
            publish(provider,"unexpected_provider_route");raise native_llm.BackendError("permission_denied","unexpected batch endpoint/transport; no request sent")
        try: result=orig(self,body)
        except Exception as e:
            reason=_error_reason(e)
            if reason:publish(provider,reason)
            raise
        reason=_response_barrier(result)
        if reason:
            publish(provider,reason)
            raise native_llm.BackendError("permission_denied","provider refused this request; retained the checkpoint")
        return result
    gated._batch_auth_gate=str(path);cls._request=gated

@dataclass
class Fence:
    epoch:float
    offsets:dict=field(default_factory=dict)
def _regular(path):
    f=os.fdopen(os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW),"rb")
    st=os.fstat(f.fileno())
    if not stat.S_ISREG(st.st_mode):f.close();raise CredentialError("invalid_receipts_file_type")
    return f,st
def capture_offsets(paths):
    """Capture end-of-file offsets of native call_attempts receipts BEFORE starting workers."""
    state=Fence(time.time())
    for raw in paths:
        path=Path(raw).absolute()
        if path.name!="call_attempts.jsonl":continue
        try:f,st=_regular(path)
        except FileNotFoundError:continue
        except OSError:raise CredentialError("unreadable_receipts_file") from None
        with f: state.offsets[str(path)]=(st.st_dev,st.st_ino,st.st_size)
    return state
def new_barriers(fence,paths=None):
    """Inspect append-only actual attempts after the session boundary. Never read prompts.

    Return list of {category,provider,request,source}; update offsets in place. Receipt
    files must be passed from trusted native run directories, not supervisor/history copies.
    At most 8 MiB of clean completed lines/file are advanced per poll.
    """
    hits=[]
    for raw in list(dict.fromkeys([*fence.offsets,*map(str,paths or ())])):
        p=Path(raw).absolute()
        if p.name!="call_attempts.jsonl":continue
        try:f,st=_regular(p)
        except FileNotFoundError:continue
        except OSError:raise CredentialError("unreadable_receipts_file") from None
        with f:
            prev=fence.offsets.get(str(p))
            pos=prev[2] if prev and prev[0:2]==(st.st_dev,st.st_ino) and st.st_size>=prev[2] else 0
            f.seek(pos);start=pos
            while pos-start<8_388_608:
                line=f.readline(LIMIT+1)
                if not line:break
                if len(line)>LIMIT:raise CredentialError("oversized_attempt_receipt")
                if not line.endswith(b"\n"):break
                pos=f.tell()
                try:r=json.loads(line)
                except (ValueError,UnicodeError):raise CredentialError("invalid_native_attempt_receipt") from None
                if not isinstance(r,dict) or r.get("ok") is not False:continue
                begun=r.get("started_at")
                if not isinstance(begun,(int,float)) or isinstance(begun,bool) or not (fence.epoch<=begun<=time.time()+30):continue
                why=barrier(r);provider=r.get("provider")
                if not why or provider not in ("packy","ark"):continue
                key=r.get("request_hash")
                key=key if isinstance(key,str) and re.fullmatch("[0-9a-f]{12,64}",key) else None
                hits.append({"category":why,"provider":provider,"request":key,"source":str(p)})
            fence.offsets[str(p)]=(st.st_dev,st.st_ino,pos)
    return hits
