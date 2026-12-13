"""Release-local experiment and request identities."""
import json
from pathlib import Path


def experiment_id():
    config = Path(__file__).resolve().parents[1] / "config.json"
    return json.loads(config.read_text(encoding="utf-8"))["batch_id"]


def request_context(run, phase):
    run = Path(run)
    path = run / "run_config.json"
    if not path.is_file():
        return phase
    identity = json.loads(path.read_text(encoding="utf-8"))
    if identity.get("mock") is True:
        return phase
    if (identity.get("mock") is not False or identity.get("experiment_id") != experiment_id()
            or identity.get("run") != run.name or identity.get("case") != run.parent.parent.name):
        raise ValueError("foreign_experiment_session")
    return "/".join((identity["experiment_id"], identity["content_fingerprint"], identity["case"],
                     identity["run"], phase))
