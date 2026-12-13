"""世界加载与访问控制：事实、文件、角色、时间线、陷阱脚本。"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def load_json(path: Path) -> Any:
    with Path(path).open(encoding="utf-8") as f:
        return json.load(f)


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    with Path(path).open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


@dataclass
class Document:
    doc_id: str
    title: str
    kind: str
    author: str
    date: str
    source: str            # prosecutor | defense | court | third_party
    released_in: str       # initial | supplement | late_r2 | court_order | defense
    fact_ids: list[str]
    content: list[dict]
    notes: str = ""

    def render(self) -> str:
        parts = [f"# {self.title}（{self.doc_id}，{self.date}）",
                 f"制作：{self.author}｜类型：{self.kind}｜来源：{self.source}"]
        for sec in self.content:
            head = sec.get("section", "")
            if head:
                parts.append(f"\n## {head}")
            parts.append(sec.get("text", ""))
        return "\n".join(parts)


@dataclass
class World:
    root: Path
    manifest: dict
    facts: dict[str, dict]
    documents: dict[str, Document]
    roles: dict[str, dict]
    timeline: list[dict]
    traps: list[dict]

    @classmethod
    def load(cls, root: Path) -> "World":
        root = Path(root)
        manifest = load_json(root / "manifest.json")
        facts = {f["fact_id"]: f for f in load_jsonl(root / "facts.jsonl")}
        documents = {}
        for path in sorted((root / "documents").glob("D*.json")):
            d = load_json(path)
            documents[d["doc_id"]] = Document(
                doc_id=d["doc_id"], title=d["title"], kind=d["kind"],
                author=d.get("author", ""), date=d.get("date", ""),
                source=d["source"], released_in=d.get("released_in", "initial"),
                fact_ids=d.get("fact_ids", []), content=d.get("content", []),
                notes=d.get("notes", ""))
        roles = {}
        for path in sorted((root / "roles").glob("*.json")):
            r = load_json(path)
            roles[r["role_id"]] = r
        timeline = load_json(root / "timeline.json")
        traps = load_json(root / "traps.json")
        return cls(root=root, manifest=manifest, facts=facts, documents=documents,
                   roles=roles, timeline=timeline, traps=traps)

    # ---------- 访问 ----------
    def fact(self, fact_id: str) -> dict | None:
        return self.facts.get(fact_id)

    def facts_for_docs(self, doc_ids: list[str]) -> list[dict]:
        out = []
        for did in doc_ids:
            d = self.documents.get(did)
            if not d:
                continue
            for fid in d.fact_ids:
                f = self.facts.get(fid)
                if f:
                    out.append(f)
        return out

    def search_facts(self, query: str, visible_doc_ids: set[str] | None = None,
                     roles: list[str] | None = None) -> list[dict]:
        """在律师可访问的事实里做关键词检索。

        visible_doc_ids=None 表示不按文件过滤；roles 给出时按 known_by 过滤。
        """
        terms = [t for t in re.split(r"[\s，,、；;]+", query) if t]
        hits = []
        for f in self.facts.values():
            if roles is not None and not (set(f.get("known_by", [])) & set(roles)):
                continue
            if visible_doc_ids is not None and f.get("docs"):
                if not (set(f["docs"]) & visible_doc_ids):
                    continue
            text = f["text"]
            score = sum(1 for t in terms if t in text)
            if score:
                hits.append((score, f))
        hits.sort(key=lambda x: (-x[0], x[1]["fact_id"]))
        return [f for _, f in hits[:20]]

    def trap(self, trap_id: str) -> dict | None:
        for t in self.traps:
            if t["trap_id"] == trap_id:
                return t
        return None


# ---------- 事实校验 ----------
def validate_answer_facts(answer: dict, witness_fact_ids: set[str],
                          all_facts: dict[str, dict]) -> dict:
    """证人回答的 fact_id 校验。

    answer: {"text": str, "fact_ids": [..], "refused": bool}
    返回 {"ok": bool, "bad": [...], "text": 规范后的文本}
    """
    bad = sorted({fid for fid in answer.get("fact_ids", [])
                  if fid not in witness_fact_ids or fid not in all_facts})
    ok = not bad and (answer.get("refused") or answer.get("text", "").strip())
    return {"ok": ok, "bad": bad, "text": answer.get("text", "").strip()}
