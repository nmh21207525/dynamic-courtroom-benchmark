#!/usr/bin/env python3
"""冻结世界、引擎与评分标准，记录 sha256 与时间。

用法：
  python3 scripts/freeze.py --label pre_freeze_v1
  python3 scripts/freeze.py --label frozen_v1 --final   # 正式冻结，之后只允许修 bug
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGETS = ["world", "legal_corpus", "engine", "rubric"]


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def collect() -> dict:
    files = {}
    for target in TARGETS:
        base = ROOT / target
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(ROOT).as_posix()
            # 不把运行产物、缓存、raw 网页计入冻结（raw 只作证据）
            if any(seg in rel for seg in ("__pycache__", ".DS_Store")):
                continue
            if rel.startswith("legal_corpus/raw/"):
                continue
            files[rel] = digest(path)
    return files


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--final", action="store_true")
    args = ap.parse_args()
    files = collect()
    combined = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    record = {
        "label": args.label,
        "final": args.final,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "file_count": len(files),
        "combined_sha256": combined,
        "files": files,
    }
    out_dir = ROOT / "rubric" / "freezes"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{args.label}.json"
    out.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"label": args.label, "final": args.final, "file_count": len(files),
                      "combined_sha256": combined, "path": str(out)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
