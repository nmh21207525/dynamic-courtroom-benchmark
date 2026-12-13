#!/usr/bin/env python3
"""003 单案入口。prepare/status 离线；fresh 创建新实验；run 仅在新实验目录启动。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parent
CASE, NAME = "003", "003_Moore"
POLICY = "fresh_policy_003.json"
MARKER = ".case-fresh-workspace.json"
PROTOCOL = "003-fresh-calibration-policy-v1"
BASE = "_native_runtime_003.py"
SHIM = "fresh_runner_entry_003.py"
FRESH = "runner_003_fresh.py"
SHARED = ("case_runner.py", FRESH, "worker.py", "bridge.py", "codex_transport.py",
          "source_manifest.json", "single_case_provenance.json")
# The extra wrapper exists in the archive under SHIM and is installed as runner.py
# in the generated workspace. The audited runner.py remains byte-identical as BASE.
FRESH_FILES = (*SHARED, BASE, "runner.py")

def read(path):
    return json.loads(path.read_text(encoding="utf-8"))

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def mapped(name, fresh):
    if not fresh:
        if name == BASE: return "runner.py"
        if name == "runner.py": return SHIM
    return name

def verify_layout(root, *, need_fresh=False):
    root = Path(root)
    is_fresh = (root / MARKER).is_file()
    if need_fresh and not is_fresh:
        raise ValueError("此目录不是新实验目录；请先用 case_runner.py fresh 创建独立目录。")
    policy = read(root / POLICY)
    hashes = policy["runtime_sha256"]
    if (policy["protocol"] != PROTOCOL or policy["case"] != CASE or
            policy["reference_target"] != 85 or set(hashes) != set(FRESH_FILES)):
        raise ValueError("003 新实验协议或文件清单无效。")
    for name, expected in hashes.items():
        if digest(root / mapped(name, is_fresh)) != expected:
            raise ValueError("来源或启动器校验失败：" + name)
    if is_fresh:
        marker = read(root / MARKER)
        expected = {"case": CASE, "purpose": "fresh_native_run", "protocol": PROTOCOL,
                    "policy_sha256": digest(root / POLICY),
                    "source_manifest_sha256": hashes["source_manifest.json"]}
        if not isinstance(marker, dict) or any(marker.get(k) != v for k,v in expected.items()):
            raise ValueError("新实验标记与协议或原件不一致。")
        try:
            if str(uuid.UUID(marker["workspace_id"])) != marker["workspace_id"]:
                raise ValueError()
        except (KeyError, AttributeError, TypeError, ValueError):
            raise ValueError("新实验编号无效。") from None
    else:
        marker = None
        for name, expected in policy["historical_basis_sha256"].items():
            if digest(root / name) != expected:
                raise ValueError("归档来源校验失败：" + name)
    return policy, marker

def native(*args):
    filename = FRESH if (ROOT / MARKER).is_file() else "runner.py"
    return subprocess.run([sys.executable, "-B", str(ROOT / filename), *args],
                          cwd=ROOT, check=False).returncode

def fresh(raw_dest):
    dest = Path(raw_dest).expanduser().resolve()
    if dest.exists() or dest.is_relative_to(ROOT):
        raise ValueError("目标必须是原生工程以外、尚不存在的新目录。")
    policy, parent_marker = verify_layout(ROOT)
    if native("prepare", "--case", CASE):
        raise ValueError("来源校验失败，不创建新工作区。")
    dest.mkdir(parents=True, exist_ok=False)
    try:
        manifest = read(ROOT / "source_manifest.json")
        for rel in (*FRESH_FILES, POLICY, "source.zip", *manifest["copied_files"]):
            src = ROOT / mapped(rel, parent_marker is not None)
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
        (dest / "cases" / NAME / "scores").mkdir(exist_ok=True)
        marker = {"case": CASE, "purpose": "fresh_native_run", "protocol": PROTOCOL,
                  "workspace_id": str(uuid.uuid4()), "policy_sha256": digest(dest / POLICY),
                  "source_manifest_sha256": policy["runtime_sha256"]["source_manifest.json"]}
        (dest / MARKER).write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8")
        subprocess.run([sys.executable, "-B", str(dest / FRESH), "prepare"], cwd=dest, check=True)
    except BaseException:
        shutil.rmtree(dest)
        raise
    print("新实验目录：", dest)
    print("进入该目录后：python3 case_runner.py status；在线运行：python3 case_runner.py run --codex-executable /完整路径/codex")
    return 0

def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("prepare", help="核验来源与登记哈希；不调用模型")
    sub.add_parser("status", help="仅显示本案状态")
    f = sub.add_parser("fresh", help="建立全新实验目录，不复制旧运行"); f.add_argument("directory")
    r = sub.add_parser("run", help="按本案新实验校准规则启动")
    r.add_argument("--codex-executable", help="官方 Codex CLI 可执行文件")
    a = p.parse_args()
    try:
        if a.cmd == "fresh": return fresh(a.directory)
        if a.cmd == "run":
            verify_layout(ROOT, need_fresh=True)
            exe = shutil.which(a.codex_executable or os.getenv("CODEX_EXECUTABLE") or "codex")
            if not exe:
                raise ValueError("未找到 Codex CLI；请用 --codex-executable 指定。")
            return native("run", "--case", CASE, "--foreground", "--codex-executable", str(Path(exe).resolve()))
        if a.cmd == "prepare":
            verify_layout(ROOT)
        return native(a.cmd, "--case", CASE)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        print("[停止]", exc, file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
