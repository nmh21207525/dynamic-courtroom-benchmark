"""Append-only hash-chained event journal (compatible with the original delivery)."""
from __future__ import annotations
import hashlib, json, os
from pathlib import Path


def canonical(v):
    return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


class Journal:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.entries = []
        self._prev = "0" * 64
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    e = json.loads(line)
                    self.entries.append(e)
                    self._prev = e["hash"]

    def append(self, record: dict) -> dict:
        e = dict(record)
        e["seq"] = len(self.entries) + 1
        e["prev_hash"] = self._prev
        e["hash"] = hashlib.sha256((self._prev + canonical(e)).encode()).hexdigest()
        self._prev = e["hash"]
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        self.entries.append(e)
        return e

    def verify(self) -> bool:
        prev = "0" * 64
        for e in self.entries:
            body = {k: v for k, v in e.items() if k != "hash"}
            if e["prev_hash"] != prev:
                return False
            if hashlib.sha256((prev + canonical(body)).encode()).hexdigest() != e["hash"]:
                return False
            prev = e["hash"]
        return True
