"""Explicit, frozen lineage for the authorized completion-validator correction.

Existing run configurations and score bindings keep their original identities.
Only configurations individually pinned in continuation.json may be resumed by
the corrected source revision. No model, prompt, rubric, or score is migrated.
"""
import hashlib
import json
from pathlib import Path

from freeze import ROOT


def load(path):
    return json.loads(path.read_bytes())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_fingerprint(run, current_version):
    run = Path(run).resolve()
    config_path = run / "run_config.json"
    if not config_path.is_file():
        return current_version
    config = load(config_path)
    original = config.get("content_fingerprint")
    if original == current_version:
        return original
    lineage = load(ROOT / "continuation.json")
    relative = run.relative_to(ROOT).as_posix()
    pinned = lineage.get("runs", {}).get(relative, {})
    if (lineage.get("schema") != "fresh12-authorized-validation-continuation-v1"
            or original != lineage.get("parent_freeze_version")
            or config.get("mock") is not False
            or digest(config_path) != pinned.get("run_config_sha256")):
        raise RuntimeError("unregistered_run_revision_continuation")
    return original


def delivery_version(case_id, current_version):
    lineage = load(ROOT / "continuation.json")
    pinned = lineage.get("preserved_deliveries", {}).get(case_id)
    if not pinned:
        return current_version
    record_path = ROOT / "formal_results" / pinned["freeze_version"] / case_id / "delivery.json"
    if digest(record_path) != pinned["delivery_metadata_sha256"]:
        raise RuntimeError("preserved_delivery_metadata_changed")
    record = load(record_path)
    archive = Path(record["archive"]).resolve()
    archive.relative_to(record_path.parent.resolve())
    if (record.get("formal_evaluation_completed") is not True
            or record.get("archive_sha256") != pinned["archive_sha256"]
            or digest(archive) != pinned["archive_sha256"]):
        raise RuntimeError("preserved_delivery_archive_changed")
    return pinned["freeze_version"]
