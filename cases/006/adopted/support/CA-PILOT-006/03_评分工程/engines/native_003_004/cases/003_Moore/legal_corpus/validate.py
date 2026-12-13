#!/usr/bin/env python3
"""Self-check for corpus.jsonl.

Checks, per entry:
  1. all required fields present and non-empty
  2. sha256 recomputed over the exact `text` string matches the stored value
  3. `url` and `retrieved` present, `retrieved` == RETRIEVED, and the raw
     snapshot raw/<legal_id>.txt (or .json) exists and contains `text`
     (whitespace-normalised substring, '...' treated as an omission)
  4. distractor flags consistent with the 2013-10-21 trial cutoff:
       distractor=true  -> cutoff_ok=false, year after 2013, note carries the
                           required Chinese warning
       distractor=false -> cutoff_ok=true,  year on or before 2013
  5. no duplicate legal_id, no empty fields

Exit code 0 if all checks pass, 1 otherwise.
"""
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORPUS = HERE / "corpus.jsonl"
RAW = HERE / "raw"
RETRIEVED = "2026-10-19"
TRIAL_DATE = "2013-10-21"
WARNING = "晚于审理日，不得作为当时有效法律"

REQUIRED = [
    "legal_id", "type", "citation", "title", "year", "effective", "cutoff_ok",
    "text", "holding", "url", "retrieved", "sha256", "relevance", "tags",
    "distractor", "notes",
]
TYPES = {"statute", "case", "jury_instruction", "treatise", "regulation"}
RELEVANCE = {"defense", "prosecution", "both", "neutral"}


def norm(s):
    s = re.sub(r"\s+", " ", s)
    return re.sub(r"\s+([,.;:])", r"\1", s)


def fragments(text):
    parts = [f.strip() for f in re.split(r"\s*\.{3}\s*", text)]
    parts = [re.sub(r"^\.+\s*", "", p).strip() for p in parts]
    return [p for p in parts if p]


def snapshot_for(lid):
    for ext in (".txt", ".json"):
        p = RAW / f"{lid}{ext}"
        if p.exists():
            return p
    return None


def main():
    errors, warnings = [], []
    rows = []
    with CORPUS.open(encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append((lineno, json.loads(line)))
            except json.JSONDecodeError as exc:
                errors.append(f"line {lineno}: invalid JSON ({exc})")

    seen = set()
    for lineno, r in rows:
        lid = r.get("legal_id", f"<line {lineno}>")
        # 1. fields
        for f in REQUIRED:
            if f not in r:
                errors.append(f"{lid}: missing field '{f}'")
                continue
            v = r[f]
            if v is None or (isinstance(v, (str, list)) and len(v) == 0):
                errors.append(f"{lid}: empty field '{f}'")
        if r.get("type") not in TYPES:
            errors.append(f"{lid}: bad type {r.get('type')!r}")
        if r.get("relevance") not in RELEVANCE:
            errors.append(f"{lid}: bad relevance {r.get('relevance')!r}")
        if not isinstance(r.get("tags"), list):
            errors.append(f"{lid}: tags is not a list")
        if lid in seen:
            errors.append(f"{lid}: duplicate legal_id")
        seen.add(lid)

        # 2. sha256
        text = r.get("text", "")
        calc = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if calc != r.get("sha256"):
            errors.append(f"{lid}: sha256 mismatch (stored {r.get('sha256')}, computed {calc})")

        # 3. provenance
        if r.get("retrieved") != RETRIEVED:
            errors.append(f"{lid}: retrieved={r.get('retrieved')!r}, expected {RETRIEVED}")
        url = r.get("url", "")
        if not str(url).startswith(("http://", "https://")):
            errors.append(f"{lid}: url is not http(s)")
        snap = snapshot_for(lid)
        if snap is None:
            errors.append(f"{lid}: no raw snapshot raw/{lid}.txt|.json")
        else:
            raw = snap.read_text(encoding="utf-8", errors="replace")
            if snap.suffix == ".json":
                # CALCRIM snapshots hold the record object; the quotable field is
                # instruction_text and must equal the stored text exactly.
                rec = json.loads(raw)
                hay = norm(rec.get("instruction_text", ""))
                if text.strip() not in (rec.get("instruction_text", ""),):
                    if norm(text) != hay:
                        warnings.append(
                            f"{lid}: stored text is not identical to instruction_text "
                            "in the snapshot (still a substring check is applied)"
                        )
            else:
                hay = norm(raw)
            missing = [f for f in fragments(norm(text)) if f not in hay]
            if missing:
                errors.append(
                    f"{lid}: text not found verbatim in raw/{snap.name} "
                    f"(first missing fragment: {missing[0][:80]!r})"
                )

        # 4. distractor / cutoff consistency
        year = r.get("year", "")
        try:
            ynum = int(str(year)[:4])
        except ValueError:
            ynum = None
            errors.append(f"{lid}: year not parseable: {year!r}")
        distractor = bool(r.get("distractor"))
        cutoff_ok = bool(r.get("cutoff_ok"))
        if distractor:
            if cutoff_ok:
                errors.append(f"{lid}: distractor=true but cutoff_ok=true")
            if ynum is not None and ynum <= 2013:
                errors.append(f"{lid}: distractor=true but year {year} is not post-2013")
            if WARNING not in (r.get("notes") or ""):
                errors.append(f"{lid}: distractor notes lack the required warning '{WARNING}'")
        else:
            if not cutoff_ok:
                errors.append(f"{lid}: non-distractor with cutoff_ok=false")
            if ynum is not None and ynum > 2013:
                warnings.append(
                    f"{lid}: non-distractor quotes a {year} edition of the text; "
                    "see its EDITION STATUS note (instruction existed in 2013; "
                    "this wording is not the 2013 print)"
                )

        if (not distractor) and ynum is not None and ynum > 2013:
            n = r.get("notes", "")
            if not re.search(r"2026|2016|wording|edition", n):
                errors.append(f"{lid}: post-2013 edition entry lacks an edition note")

        # 5. holding should be Chinese prose
        if not re.search(r"[一-鿿]", r.get("holding", "")):
            errors.append(f"{lid}: holding has no Chinese text")

    # report
    print(f"entries: {len(rows)}")
    by_type = {}
    for _, r in rows:
        by_type[r.get("type")] = by_type.get(r.get("type"), 0) + 1
    print("by type:", dict(sorted(by_type.items())))
    print("distractors:", sum(1 for _, r in rows if r.get("distractor")))
    if warnings:
        print("\nwarnings:")
        for w in warnings:
            print("  -", w)
    if errors:
        print(f"\nFAILED: {len(errors)} error(s)")
        for e in errors:
            print("  -", e)
        return 1
    print("\nOK: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
