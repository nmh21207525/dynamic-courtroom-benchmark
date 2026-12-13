#!/usr/bin/env python3
"""生成一个最小世界（仅用于离线自测，不用于正式运行）。"""
import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
from tests.test_engine import build_min_world
out = Path(sys.argv[1])
w = build_min_world(out)
print(json.dumps({"world": str(out), "facts": len(w.facts), "docs": len(w.documents)}))
