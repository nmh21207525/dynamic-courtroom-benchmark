"""Create and verify the immutable benchmark source manifest."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "freeze" / "manifest.json"
EXCLUDED_PARTS = {
    "__pycache__", "runtime_state", "formal_results", "exclusion_results", "formal_scores", "offline_tests", "runs", "freeze"
}
EXCLUDED_NAMES = {
    ".run.lock", ".launch.lock", "STOP_REQUESTED.json", "active.json", "last_error.json",
    "launch.json", "pipeline.log", "usage_ledger.jsonl", "report.html",
}


def digest_file(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def files() -> dict:
    result = {}
    for path in sorted(ROOT.rglob("*")):
        relative = path.relative_to(ROOT)
        if (not path.is_file() or any(part in EXCLUDED_PARTS for part in relative.parts)
                or path.name in EXCLUDED_NAMES or path.suffix == ".pyc"):
            continue
        result[relative.as_posix()] = digest_file(path)
    return result


def build() -> dict:
    rows = files()
    version = hashlib.sha256(canonical(rows).encode("utf-8")).hexdigest()
    return {
        "schema": "court-fresh7-freeze-v1",
        "version": version,
        "created_epoch": time.time(),
        "files": rows,
        "runtime_exclusions": sorted(EXCLUDED_PARTS),
    }


def save(value: dict) -> None:
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    temporary = MANIFEST.with_name(MANIFEST.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        stream.write(canonical(value) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(MANIFEST)


def create() -> dict:
    if MANIFEST.exists():
        raise RuntimeError("freeze manifest already exists")
    result = build()
    save(result)
    return result


def verify() -> dict:
    if not MANIFEST.is_file():
        raise RuntimeError("benchmark is not frozen")
    saved = json.loads(MANIFEST.read_text(encoding="utf-8"))
    current = build()
    if saved.get("version") != current["version"] or saved.get("files") != current["files"]:
        raise RuntimeError("frozen_source_hash_changed")
    return saved


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("create", "verify"))
    arguments = parser.parse_args()
    record = create() if arguments.command == "create" else verify()
    print(record["version"])
