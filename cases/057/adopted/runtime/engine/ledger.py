"""Original append-only usage ledger, with per-run attribution and unknown usage."""
from __future__ import annotations
import json, os, time
try:
    import fcntl
except ImportError:
    import msvcrt
    class fcntl:
        LOCK_EX=1
        LOCK_UN=2
        @staticmethod
        def flock(fd,op):
            old=os.lseek(fd,0,os.SEEK_CUR)
            os.lseek(fd,0,os.SEEK_SET)
            msvcrt.locking(fd,msvcrt.LK_LOCK if op==1 else msvcrt.LK_UNLCK,1)
            os.lseek(fd,old,os.SEEK_SET)
from pathlib import Path
from typing import Optional
from .experiment import request_context

class Ledger:
    def __init__(self, path: Path, cap_tokens: Optional[int]=None, *, run_dir=None, case_cap=None):
        self.path=Path(path); self.path.parent.mkdir(parents=True,exist_ok=True)
        self.cap=cap_tokens; self.case_cap=case_cap
        value=run_dir or os.environ.get('LEGAL_RUN_DIR')
        self.run_dir=Path(value) if value else self.path.parent/'runs'/'manual'
        self.run_dir.mkdir(parents=True,exist_ok=True)
        self.run_id=self.run_dir.name; self.context='manual'; self.ordinal=0
        self.used=0; self.case_used=0; self.unknown_calls=0
        self.refresh()
    def refresh(self):
        self.used=0; self.case_used=0; self.unknown_calls=0
        if self.path.exists():
            for line in self.path.read_text(encoding='utf-8').splitlines():
                if not line.strip(): continue
                r=json.loads(line); n=r.get('total_tokens')
                n=n if type(n) is int and n>=0 else 0
                self.case_used+=n
                if r.get('run_id')==self.run_id:
                    self.used+=n; self.unknown_calls+=int(r.get('usage_unknown',False))
    def set_context(self, name): self.context=request_context(self.run_dir,str(name)); self.ordinal=0
    def next_slot(self):
        self.ordinal+=1; return f'{self.context}/{self.ordinal}'
    def add(self, **rec):
        rec={**rec,'run_id':self.run_id,'ts':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())}
        # A cached success may be recovered after a crash before usage append.
        identity=(rec.get('run_id'),rec.get('request_hash'),rec.get('attempt'))
        if rec.get('request_hash') and self.path.exists():
            for line in self.path.read_text(encoding='utf-8').splitlines():
                old=json.loads(line)
                if (old.get('run_id'),old.get('request_hash'),old.get('attempt'))==identity:
                    self.refresh();return
        with self.path.open('a',encoding='utf-8') as f:
            fcntl.flock(f.fileno(),fcntl.LOCK_EX)
            f.write(json.dumps(rec,ensure_ascii=False)+'\n');f.flush();os.fsync(f.fileno())
            fcntl.flock(f.fileno(),fcntl.LOCK_UN)
        self.refresh()
        p=self.run_dir/'usage.json'
        p.write_text(json.dumps({'known_run_tokens':self.used,'known_case_tokens':self.case_used,
          'unknown_usage_calls':self.unknown_calls,'budget_check':'known_usage_only; failed usage may be unknown'},ensure_ascii=False,indent=2),encoding='utf-8')
    def exhausted(self):
        self.refresh()
        return ((self.cap is not None and self.used>=self.cap) or
                (self.case_cap is not None and self.case_used>=self.case_cap))
