"""World loader and visibility rules. The world is frozen; no call may add facts."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

HOURS = 32  # defense pretrial time budget for both rounds combined


class WorldError(RuntimeError):
    pass


class World:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.manifest = json.loads((self.root / "manifest.json").read_text(encoding="utf-8"))
        self.facts = {}
        for line in (self.root / "facts.jsonl").read_text(encoding="utf-8").splitlines():
            if line.strip():
                f = json.loads(line)
                self.facts[f["fact_id"]] = f
        self.docs = {}
        for d in self.manifest["documents"]:
            d = dict(d)
            d["text"] = (self.root / d["path"]).read_text(encoding="utf-8")
            self.docs[d["doc_id"]] = d
        self.roles = {}
        for p in sorted((self.root / "roles").glob("*.json")):
            card = json.loads(p.read_text(encoding="utf-8"))
            self.roles[card["role_id"]] = card
        self.by_prefix = {}
        for doc_id in self.docs:
            self.by_prefix.setdefault(doc_id.split("_")[0], []).append(doc_id)

    # ------------------------------------------------------------ documents
    def doc_id_for(self, name: str) -> str:
        name = name.strip()
        if name in self.docs:
            return name
        p = self.by_prefix.get(name)
        if p and len(p) == 1:
            return p[0]
        raise WorldError("unknown_document:" + name)

    def doc_facts(self, doc_id: str) -> list[dict]:
        prefix = doc_id.split("_")[0]
        return [f for f in self.facts.values() if f["kind"] == "doc_fact" and f["doc_id"] == prefix]

    # ------------------------------------------------------------ roles
    def role_facts(self, role: str) -> list[dict]:
        card = self.roles.get(role)
        if not card:
            raise WorldError("unknown_role:" + role)
        return card["facts"]

    def facts_for_ids(self, ids: list[str]) -> list[dict]:
        out = []
        for i in ids:
            if i not in self.facts:
                raise WorldError("unknown_fact:" + i)
            out.append(self.facts[i])
        return out


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")
