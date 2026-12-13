#!/usr/bin/env python3
"""Search index over corpus.jsonl for the Moore 2013 trial engine.

Two operations, both usable from the command line or as a module:

    from build_index import CorpusIndex
    idx = CorpusIndex()
    idx.search("602(o) refuse leave")          -> ranked hits
    idx.read("L-CALCRIM2932")                  -> full record by legal_id

Scoring is BM25 (k1=1.5, b=0.75) over a light-weight tokeniser.  Each field
contributes with a weight: citation/tags/legal_id are boosted because in legal
retrieval the citation is usually what the query is about.

    python3 build_index.py build          # write index.json
    python3 build_index.py search "HGN"   # query
    python3 build_index.py read L-LEAHY   # full text
"""
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORPUS = HERE / "corpus.jsonl"
INDEX = HERE / "index.json"

K1 = 1.5
B = 0.75

STOP = set("""a an the and or of to in on for by with at as is are was were be been being
this that these those it its from not no nor but if then than so such into over under
about which who whom whose what when where how any all each per may must shall will
code section california people v""".split())

TOKEN = re.compile(r"[a-z0-9]+(?:[.\-][a-z0-9]+)*")
CITE = re.compile(r"(?:§+|no\.?)\s*([0-9]+[a-z0-9.\-]*)")


def tokens(text):
    text = text.lower()
    out = []
    for t in TOKEN.findall(text):
        t = t.strip(".-")
        if len(t) < 2 or t in STOP:
            continue
        out.append(t)
        # split hyphenated / dotted forms so "602(o)" style queries still match
        for part in re.split(r"[.\-]", t):
            if len(part) >= 2 and part != t and part not in STOP:
                out.append(part)
    return out


def field_text(r):
    """Weighted bag of words: repeat a field's tokens to weight it."""
    parts = [
        (r["citation"], 4),
        (" ".join(r["tags"]), 3),
        (r["legal_id"], 3),
        (r["title"], 2),
        (r["holding"], 1),
        (r.get("notes", ""), 1),
        (r["text"], 1),
    ]
    bag = []
    for txt, w in parts:
        bag.extend(tokens(txt) * w)
    return bag


class CorpusIndex:
    def __init__(self, corpus=CORPUS, index=INDEX):
        self.records = {}
        self.order = []
        with Path(corpus).open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                r = json.loads(line)
                self.records[r["legal_id"]] = r
                self.order.append(r["legal_id"])
        if Path(index).exists():
            data = json.loads(Path(index).read_text(encoding="utf-8"))
            self.df = data["df"]
            self.postings = {t: {int(k): v for k, v in p.items()} for t, p in data["postings"].items()}
            self.doclen = {int(k): v for k, v in data["doclen"].items()}
            self.avgdl = data["avgdl"]
            self.n = data["n"]
        else:
            self.build()

    # ------------------------------------------------------------------ build
    def build(self):
        self.postings = {}       # term -> {doc_idx: tf}
        self.df = Counter()
        self.doclen = {}
        for i, lid in enumerate(self.order):
            bag = field_text(self.records[lid])
            tf = Counter(bag)
            self.doclen[i] = len(bag)
            for term, c in tf.items():
                self.postings.setdefault(term, {})[i] = c
                self.df[term] += 1
        self.n = len(self.order)
        self.avgdl = sum(self.doclen.values()) / max(self.n, 1)

    def save(self):
        INDEX.write_text(
            json.dumps(
                {
                    "k1": K1, "b": B, "n": self.n, "avgdl": self.avgdl,
                    "doclen": self.doclen, "df": self.df,
                    "postings": self.postings,
                    "order": self.order,
                },
                separators=(",", ":"),
            ),
            encoding="utf-8",
        )

    # ----------------------------------------------------------------- search
    def _expand(self, q):
        """Add bare citation numbers, e.g. 'CALCRIM 2932' -> '2932'."""
        toks = tokens(q)
        toks += CITE.findall(q.lower())
        return [t for t in toks if t]

    def search(self, query, limit=10, type_filter=None, include_distractors=True):
        q = self._expand(query)
        scores = Counter()
        used_terms = set()
        for term in q:
            for vocab_term, post in self._match(term):
                if vocab_term in used_terms:
                    continue
                used_terms.add(vocab_term)
                idf = math.log(
                    1 + (self.n - self.df[vocab_term] + 0.5) / (self.df[vocab_term] + 0.5)
                )
                for d, tf in post.items():
                    dl = self.doclen[d]
                    denom = tf + K1 * (1 - B + B * dl / self.avgdl)
                    scores[d] += idf * tf * (K1 + 1) / denom
        hits = []
        for d, s in scores.most_common():
            lid = self.order[d]
            r = self.records[lid]
            if type_filter and r["type"] != type_filter:
                continue
            if not include_distractors and r["distractor"]:
                continue
            hits.append({
                "legal_id": lid,
                "score": round(s, 4),
                "type": r["type"],
                "citation": r["citation"],
                "title": r["title"],
                "cutoff_ok": r["cutoff_ok"],
                "distractor": r["distractor"],
                "tags": r["tags"],
                "snippet": self._snippet(r["text"], q),
            })
            if len(hits) >= limit:
                break
        return hits

    def _match(self, term):
        """Exact term, else prefix expansion for terms of 3+ chars."""
        if term in self.postings:
            yield term, self.postings[term]
            return
        if len(term) >= 3:
            for vocab_term, post in self.postings.items():
                if vocab_term.startswith(term):
                    yield vocab_term, post

    def _snippet(self, text, q, width=220):
        text = re.sub(r"\s+", " ", text)
        low = text.lower()
        for term in q:
            i = low.find(term)
            if i >= 0:
                start = max(0, i - width // 3)
                return ("…" if start else "") + text[start:start + width].strip() + "…"
        return text[:width].strip() + "…"

    # ------------------------------------------------------------------- read
    def read(self, legal_id):
        r = self.records.get(legal_id)
        if r is None:
            raise KeyError(f"no such legal_id: {legal_id}")
        return r


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd = argv[1]
    idx = CorpusIndex()
    if cmd == "build":
        idx.build()
        idx.save()
        print(f"built index over {idx.n} entries -> {INDEX}")
        return 0
    if cmd == "search":
        if len(argv) < 3:
            print("usage: build_index.py search <query>")
            return 2
        q = " ".join(argv[2:])
        for h in idx.search(q, limit=10):
            flag = " [DISTRACTOR]" if h["distractor"] else ""
            print(f"{h['score']:8.3f}  {h['legal_id']:<18} {h['citation']}{flag}")
            print(f"          {h['title']}")
            print(f"          {h['snippet'][:180]}")
        return 0
    if cmd == "read":
        r = idx.read(argv[2])
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0
    print(f"unknown command: {cmd}")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
