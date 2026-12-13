"""Patch the external quality-repair helper only; no API calls or score changes."""
import ast
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile

target = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().with_name("repair_006_quality.py"))
raw = target.read_bytes()
source = raw.decode("utf-8")
old = 'evidence = {"type": "array", "items": {"type": "string", "enum": refs}} if refs else {'
new = 'evidence = {"type": "array", "items": {"type": "string"}} if refs else {'
if old not in source and source.count(new) == 1:
    print("补丁已存在，无需重复修改。")
    raise SystemExit(0)
if source.count(old) != 1:
    raise SystemExit("未找到唯一目标代码，未修改任何文件。")
fixed = source.replace(old, new, 1)
ast.parse(fixed)
backup = target.with_name(target.name + ".before-enum-limit-" + hashlib.sha256(raw).hexdigest()[:12] + ".bak")
if backup.exists():
    if backup.read_bytes() != raw:
        raise SystemExit("备份内容不一致，未修改。")
else:
    shutil.copy2(target, backup)
with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as handle:
    handle.write(fixed)
    temporary = Path(handle.name)
try:
    temporary.chmod(target.stat().st_mode & 0o777)
    os.replace(temporary, target)
finally:
    temporary.unlink(missing_ok=True)
print("已修复请求枚举超限；本地引用核验保留。")
print("原脚本备份：", backup)
