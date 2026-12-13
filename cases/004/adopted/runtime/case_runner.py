#!/usr/bin/env python3
"""单案原生入口。归档只读，新的在线实验只在 fresh 创建的独立目录中启动。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
CASE = '004'
NAME = '004_Munoz'
LAUNCHER = ("runner.py", "worker.py", "bridge.py", "codex_transport.py")
MARKER = ".case-fresh-workspace.json"

def native(*args):
    return subprocess.run([sys.executable, "-B", str(ROOT / "runner.py"), *args],
                          cwd=ROOT, check=False).returncode

def fresh(raw_dest):
    dest = Path(raw_dest).expanduser().resolve()
    if dest.exists() or dest.is_relative_to(ROOT):
        raise SystemExit("目标必须是原生工程以外、尚不存在的新目录。")
    if native("prepare"):
        raise SystemExit("来源校验失败，不创建新工作区。")
    dest.mkdir(parents=True, exist_ok=False)
    try:
        m = json.loads((ROOT / "source_manifest.json").read_text(encoding="utf-8"))
        for rel in (*LAUNCHER, "case_runner.py", "source.zip", "source_manifest.json", "single_case_provenance.json", *m["copied_files"]):
            src, target = ROOT / rel, dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
        (dest / "cases" / NAME / "scores").mkdir(parents=True, exist_ok=True)
        (dest / MARKER).write_text(json.dumps({"case": CASE, "purpose": "fresh_native_run",
              "source_manifest_sha256": hashlib.sha256((dest / "source_manifest.json").read_bytes()).hexdigest()}),
              encoding="utf-8")
        subprocess.run([sys.executable, "-B", str(dest / "runner.py"), "prepare"], cwd=dest, check=True)
    except BaseException:
        shutil.rmtree(dest)
        raise
    print("新实验目录：", dest)
    print("进入该目录后：python3 case_runner.py status；在线运行：python3 case_runner.py run --codex-executable /完整路径/codex")
    return 0

def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("prepare", help="校验单案来源与已登记的文件哈希；不调用模型")
    sub.add_parser("status", help="只显示本案的原生启动状态")
    f = sub.add_parser("fresh", help="创建单案空白实验目录；不复制既有庭审、输出和启动状态"); f.add_argument("directory")
    r = sub.add_parser("run", help="在新实验目录前台启动本案原生在线流程")
    r.add_argument("--codex-executable", help="已安装并可执行的官方 Codex CLI 的完整路径")
    a = p.parse_args()
    if a.cmd == "fresh": return fresh(a.directory)
    if a.cmd == "run":
        marker = ROOT / MARKER
        if not marker.is_file() or json.loads(marker.read_text(encoding="utf-8")).get("case") != CASE:
            raise SystemExit("此目录包含归档运行；请先执行 fresh 创建新实验目录，然后从新目录启动。")
        exe = a.codex_executable or os.getenv("CODEX_EXECUTABLE") or shutil.which("codex")
        if not exe or not shutil.which(exe):
            raise SystemExit("未找到 Codex CLI；请用 --codex-executable 指定已安装的可执行文件。")
        return native("run", "--case", CASE, "--foreground", "--codex-executable", str(Path(shutil.which(exe)).resolve()))
    return native(a.cmd, "--case", CASE)

if __name__ == "__main__":
    raise SystemExit(main())
