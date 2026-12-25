#!/usr/bin/env python3
"""opencode-toolkit 自己的 /ship 检查：提交前运行本仓库单元测试。

由 tools/ship.py 调用；SHIP_DRY_RUN=1 时只打印计划。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def changed_files():
    files_file = os.environ.get("SHIP_FILES_FILE")
    if files_file and Path(files_file).is_file():
        return json.loads(Path(files_file).read_text(encoding="utf-8"))
    return sys.argv[1:]


def main() -> int:
    files = changed_files()
    print(f"[check] 改动文件 {len(files)} 个")
    cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests"]
    if os.environ.get("SHIP_DRY_RUN") == "1":
        print("[check] dry-run：将运行 " + " ".join(cmd))
        return 0
    print("[check] 运行单元测试：" + " ".join(cmd), flush=True)
    return subprocess.run(cmd, cwd=str(REPO_ROOT)).returncode


if __name__ == "__main__":
    sys.exit(main())
