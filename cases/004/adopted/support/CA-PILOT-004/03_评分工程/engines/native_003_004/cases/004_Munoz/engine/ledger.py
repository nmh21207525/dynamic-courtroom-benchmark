"""Token accounting. Never records keys or prompts."""
from __future__ import annotations
import json, time
from pathlib import Path


class Ledger:
    def __init__(self, path: Path, cap_tokens: int):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.cap = cap_tokens
        self.used = 0
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self.used += int(json.loads(line).get("total_tokens", 0))

    def add(self, **rec) -> None:
        rec = dict(rec)
        rec["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        self.used += int(rec.get("total_tokens", 0))
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def exhausted(self) -> bool:
        return self.used >= self.cap
