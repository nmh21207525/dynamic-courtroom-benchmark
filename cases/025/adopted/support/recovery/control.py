#!/usr/bin/env python3
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'launcher.zip'))
from recovery25 import control

if __name__ == '__main__':
    raise SystemExit(control(sys.argv[1:]))
