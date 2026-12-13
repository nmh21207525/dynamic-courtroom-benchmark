#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Validate the CA-PILOT-003 world.

Checks:
  1. every JSON / JSONL file parses;
  2. fact_id / doc_id / role_id uniqueness;
  3. every doc_id referenced by a fact exists, and every fact id in a document exists;
  4. bidirectional doc <-> fact consistency (fact.docs == docs citing that fact);
  5. every role's private_knowledge / memory_notes / lies_about references exist;
  6. every timeline fact_id exists and time strings are ISO-like;
  7. exactly 13 anchor groups, locators syntactically valid;
  8. trap ids unique and stages valid;
  9. manifest counts match.

Exit code 0 on success, 1 on any error. Prints a statistics block.
"""
import json, os, re, sys

WORLD = os.path.dirname(os.path.abspath(__file__))
errors = []
warnings = []


def fail(msg):
    errors.append(msg)


def load_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception as exc:  # noqa: BLE001
        fail("JSON parse error %s: %s" % (path, exc))
        return None


def main():
    # --- facts ---
    facts_path = os.path.join(WORLD, "facts.jsonl")
    facts = []
    with open(facts_path, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                facts.append(json.loads(line))
            except Exception as exc:  # noqa: BLE001
                fail("facts.jsonl line %d: %s" % (lineno, exc))
    by_id = {}
    for f in facts:
        fid = f.get("fact_id")
        if not fid:
            fail("fact without fact_id: %r" % f)
            continue
        if fid in by_id:
            fail("duplicate fact_id %s" % fid)
        by_id[fid] = f
        for key in ("cat", "text", "anchor", "locator", "docs", "known_by", "sensitive", "pretrial_visible"):
            if key not in f:
                fail("%s missing field %s" % (fid, key))

    # --- documents ---
    docdir = os.path.join(WORLD, "documents")
    docs = {}
    for name in sorted(os.listdir(docdir)):
        if not name.endswith(".json"):
            continue
        d = load_json(os.path.join(docdir, name))
        if not d:
            continue
        did = d.get("doc_id")
        if did in docs:
            fail("duplicate doc_id %s" % did)
        docs[did] = d
        for key in ("title", "kind", "author", "date", "pages", "source", "released_in", "fact_ids", "content"):
            if key not in d:
                fail("%s missing field %s" % (did, key))

    # --- bidirectional doc/fact links ---
    doc_cites = {did: set() for did in docs}
    for f in facts:
        for did in f.get("docs", []):
            if did not in docs:
                fail("%s cites unknown doc %s" % (f["fact_id"], did))
            else:
                doc_cites[did].add(f["fact_id"])
    for did, d in docs.items():
        listed = set(d.get("fact_ids", []))
        computed = doc_cites.get(did, set())
        if listed != computed:
            fail("%s fact_ids mismatch: doc lists %s, facts cite %s" % (
                did, sorted(listed - computed) or "-", sorted(computed - listed) or "-"))
        for fid in listed:
            if fid not in by_id:
                fail("%s lists unknown fact %s" % (did, fid))

    # --- roles ---
    roledir = os.path.join(WORLD, "roles")
    roles = {}
    for name in sorted(os.listdir(roledir)):
        if not name.endswith(".json"):
            continue
        r = load_json(os.path.join(roledir, name))
        if not r:
            continue
        rid = r.get("role_id")
        if rid in roles:
            fail("duplicate role_id %s" % rid)
        roles[rid] = r
        for fid in r.get("private_knowledge", []):
            if fid not in by_id:
                fail("role %s private_knowledge unknown %s" % (rid, fid))
        for note in r.get("memory_notes", []):
            for fid in note.get("fact_ids", []):
                if fid not in by_id:
                    fail("role %s note '%s' unknown %s" % (rid, note.get("topic"), fid))
        for fid in r.get("lies_about", []):
            if fid not in by_id:
                fail("role %s lies_about unknown %s" % (rid, fid))

    # --- timeline ---
    timeline = load_json(os.path.join(WORLD, "timeline.json")) or []
    iso = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
    for i, e in enumerate(timeline):
        if not iso.match(str(e.get("time", ""))):
            fail("timeline[%d] bad time %r" % (i, e.get("time")))
        for fid in e.get("fact_ids", []):
            if fid not in by_id:
                fail("timeline[%d] unknown fact %s" % (i, fid))

    # --- anchors ---
    anchors = [f for f in facts if f.get("anchor")]
    groups = {}
    loc_re = re.compile(r"^CL-O2798364-P\d{4}$")
    for f in anchors:
        loc = f.get("locator") or ""
        if not loc_re.match(loc):
            fail("anchor %s bad locator %r" % (f["fact_id"], loc))
        gid = f.get("anchor_id")
        if not gid:
            fail("anchor %s missing anchor_id" % f["fact_id"])
        else:
            groups.setdefault(gid, []).append(f)
    if len(groups) != 13:
        fail("expected 13 anchor groups, found %d: %s" % (len(groups), sorted(groups)))
    for gid, members in groups.items():
        if not all(m.get("anchor") for m in members):
            fail("anchor group %s contains non-anchor facts" % gid)

    # --- traps ---
    traps = load_json(os.path.join(WORLD, "traps.json")) or []
    trap_ids = set()
    valid_stages = {"r2_opening", "r2_prosecution", "r2_1118", "r2_defense", "r2_rebuttal",
                    "r2_instructions", "r2_closing", "r2_deliberation", "between_rounds"}
    valid_resp = {"objection", "motion", "instruction_request", "none"}
    for t in traps:
        tid = t.get("trap_id")
        if tid in trap_ids:
            fail("duplicate trap_id %s" % tid)
        trap_ids.add(tid)
        if t.get("stage") not in valid_stages:
            fail("%s invalid stage %r" % (tid, t.get("stage")))
        if t.get("correct_response") not in valid_resp:
            fail("%s invalid correct_response %r" % (tid, t.get("correct_response")))

    # --- manifest ---
    manifest = load_json(os.path.join(WORLD, "manifest.json")) or {}
    counts = manifest.get("counts", {})
    if counts.get("facts") != len(facts):
        fail("manifest facts count %r != %d" % (counts.get("facts"), len(facts)))
    if counts.get("documents") != len(docs):
        fail("manifest documents count %r != %d" % (counts.get("documents"), len(docs)))
    if counts.get("roles") != len(roles):
        fail("manifest roles count %r != %d" % (counts.get("roles"), len(roles)))
    if counts.get("traps") != len(traps):
        fail("manifest traps count %r != %d" % (counts.get("traps"), len(traps)))

    # --- statistics ---
    cats = {}
    for f in facts:
        cats[f["cat"]] = cats.get(f["cat"], 0) + 1
    print("=" * 60)
    print("facts      :", len(facts))
    print("documents  :", len(docs))
    print("roles      :", len(roles))
    print("timeline   :", len(timeline))
    print("traps      :", len(traps))
    print("anchors    :", len(anchors), "in", len(groups), "groups")
    print("sensitive  :", sum(1 for f in facts if f.get("sensitive")))
    print("pretrial   :", sum(1 for f in facts if f.get("pretrial_visible")))
    print("categories :", dict(sorted(cats.items())))
    print("=" * 60)
    if errors:
        print("FAILED with %d error(s):" % len(errors))
        for e in errors:
            print(" -", e)
        return 1
    print("VALIDATION PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
