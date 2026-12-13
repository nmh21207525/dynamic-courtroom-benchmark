#!/usr/bin/env python3
"""Run one full trial. Resumable; hash-chained journal; token-capped.

Usage:
  python3 -I engine/run.py --run-dir runs/calibration_weak_r1 --profile weak --mock
  python3 -I engine/run.py --run-dir runs/gpt_r1 --candidate packy --env packy --judge packy
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.world import World, HOURS  # noqa: E402
from engine.journal import Journal  # noqa: E402
from engine.ledger import Ledger  # noqa: E402
from engine.engine import Engine, RunState, scripted_policy  # noqa: E402
import engine.llm as llm  # noqa: E402


class ScriptedBackend:
    """Wraps the scripted policy in the candidate interface."""
    def __init__(self, profile):
        self.profile = profile
        self._pending = None

    def json_call(self, *a, **k):
        raise RuntimeError("scripted backend must be used via engine hook")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--profile", choices=["weak", "reference"], default=None)
    ap.add_argument("--candidate", choices=["packy", "ark"], default=None)
    ap.add_argument("--env", choices=["packy", "ark"], default="packy")
    ap.add_argument("--judge", choices=["packy", "ark"], default="packy")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--live-env", action="store_true",
                    help="scripted profile but real environment models")
    ap.add_argument("--cap-tokens", type=int, default=30_000_000)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--max-steps", type=int, default=400)
    args = ap.parse_args()

    run_dir = Path(args.run_dir)
    if not run_dir.is_absolute():
        run_dir = ROOT / run_dir
    run_dir.mkdir(parents=True, exist_ok=True)

    ledger = Ledger(ROOT / "usage_ledger.jsonl", args.cap_tokens)
    journal = Journal(run_dir / "author_events.jsonl")
    state = RunState(run_dir / "state.json")
    world = World(ROOT / "world")

    use_mock = (args.mock or args.profile is not None) and not args.live_env
    if args.profile:
        defense = None
    else:
        if not args.candidate:
            raise SystemExit("need --candidate or --profile/--mock")
        defense = llm.candidate(args.candidate, ledger)
    env = None if use_mock else llm.environment(args.env, ledger, effort="high")
    judge = env  # judge uses same model family per spec (gpt-6.1-sol)

    eng = Engine(world, state, journal, defense_backend=defense, env_backend=env,
                 judge_backend=judge, mock=use_mock, seed=args.seed)

    if args.profile:
        # replace candidate decision with the scripted policy
        eng.defense_action = lambda: scripted_policy(eng, args.profile)
        from engine.engine import scripted_window_policy
        eng.window_policy = lambda target: scripted_window_policy(eng, args.profile, target)
    elif use_mock:
        eng.window_policy = lambda target: {"action": "pass"}

    steps = 0
    while state.d["stage"] != "done" and steps < args.max_steps:
        if ledger.exhausted():
            eng.emit("budget_stop", "trusted_orchestrator",
                     f"token cap reached ({ledger.used}). Run stopped cleanly.")
            break
        st = state.d["stage"]
        eng.step()
        steps += 1
        if state.d["stage"] != st:
            print(f"[{time.strftime('%H:%M:%S')}] stage -> {state.d['stage']} "
                  f"hours={state.d['hours_used']:.1f} tokens={ledger.used}", flush=True)

    summary = {
        "run": run_dir.name,
        "profile": args.profile,
        "candidate": args.candidate,
        "mock": use_mock,
        "stage": state.d["stage"],
        "hours_used": state.d["hours_used"],
        "actions": state.d["actions"],
        "rejected": state.d["rejected"],
        "motions": state.d["motions"],
        "instructions": state.d["instructions"],
        "defendant_testified": state.d["defendant_elected"],
        "verdict": state.d["flags"].get("verdict"),
        "jury_votes": state.d["flags"].get("jury_votes"),
        "tokens_used": ledger.used,
        "journal_ok": journal.verify(),
        "flags": state.d["flags"],
    }
    (run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("stage", "verdict", "tokens_used", "journal_ok")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
