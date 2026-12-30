#!/usr/bin/env python3
"""opencode-toolkit 安装器：把 tools/ 和 commands/ 安装到 OpenCode 的全局配置目录。

用法：
    python install.py                 # 安装（macOS/Linux 默认软链接工具，Windows 默认复制）
    python install.py --copy          # 全部复制
    python install.py --link          # 工具用软链接（Windows 需要权限/开发者模式）
    python install.py --uninstall     # 卸载本工具集安装过的文件
    python install.py --config-dir /path/to/opencode   # 指定配置目录（测试用）

支持 macOS / Windows / Linux，Python 3.9+，仅使用标准库。
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

REPO_ROOT = Path(__file__).resolve().parent
SHIP_PLACEHOLDER = "{{SHIP_CMD}}"
SESSION_CLEANUP_PLACEHOLDER = "{{SESSION_CLEANUP_CMD}}"
INSTALL_PLACEHOLDER = "{{INSTALL_CMD}}"
COMMAND_PLACEHOLDERS = {
    "ship.md": {
        SHIP_PLACEHOLDER: "ship.py",
        SESSION_CLEANUP_PLACEHOLDER: "session_cleanup.py",
    },
    "install.md": {
        INSTALL_PLACEHOLDER: "install.py",
    },
}


def default_config_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / "opencode"


def _remove_existing(dest: Path) -> None:
    if dest.is_symlink() or dest.is_file():
        dest.unlink()
    elif dest.exists():
        raise SystemExit(f"[install] 无法覆盖目标（不是普通文件）：{dest}")


def _can_run(cmd: List[str]) -> bool:
    try:
        proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return proc.returncode == 0
    except OSError:
        return False


def detect_tool_cmd(script_path: Path) -> str:
    """返回写进命令模板的完整命令前缀（Python 解释器 + 工具脚本的绝对路径）。"""
    quoted_script = f'"{script_path}"'
    if os.name != "nt":
        # POSIX：直接使用当前运行安装器的解释器绝对路径（如 /usr/bin/python3）
        return f'"{sys.executable}" {quoted_script}'

    # Windows：优先用 PATH 里可直接调用的 python / py -3，这样 PowerShell 和 cmd 都能直接执行
    if _can_run(["python", "--version"]):
        return f"python {quoted_script}"
    if _can_run(["py", "-3", "--version"]):
        return f"py -3 {quoted_script}"
    # 兜底：绝对路径（PowerShell 下可能需要 & 前缀）
    return f'"{sys.executable}" {quoted_script}'


def detect_ship_cmd(ship_path: Path) -> str:
    """兼容旧调用：等价于 detect_tool_cmd。"""
    return detect_tool_cmd(ship_path)


def install(config_dir: Path, link: bool) -> int:
    tools_src = REPO_ROOT / "tools"
    commands_src = REPO_ROOT / "commands"
    tools_dst = config_dir / "tools"
    commands_dst = config_dir / "commands"

    if not tools_src.is_dir() or not commands_src.is_dir():
        print(f"[install] 找不到 tools/ 或 commands/ 目录：{REPO_ROOT}", file=sys.stderr)
        return 1

    tools_dst.mkdir(parents=True, exist_ok=True)
    commands_dst.mkdir(parents=True, exist_ok=True)

    tool_names = sorted({
        script for mapping in COMMAND_PLACEHOLDERS.values() for script in mapping.values()
    })
    tool_cmds = {
        script: detect_tool_cmd(tools_dst / script)
        for script in tool_names
    }

    tool_files = sorted(tools_src.glob("*.py"))
    command_files = sorted(commands_src.glob("*.md"))
    if not tool_files or not command_files:
        print("[install] tools/ 或 commands/ 里没有可安装的文件。", file=sys.stderr)
        return 1

    print(f"[install] 配置目录：{config_dir}")
    for src in tool_files:
        dest = tools_dst / src.name
        _remove_existing(dest)
        installed_as = "复制"
        if link:
            try:
                os.symlink(src, dest)
                installed_as = "软链接"
            except OSError as exc:
                print(f"[install] 无法创建软链接（{exc}），改为复制：{dest.name}")
                shutil.copy2(src, dest)
        else:
            shutil.copy2(src, dest)
        print(f"[install] 工具    {dest}（{installed_as}）")

    for src in command_files:
        dest = commands_dst / src.name
        text = src.read_text(encoding="utf-8")
        mapping = COMMAND_PLACEHOLDERS.get(src.name)
        if mapping:
            for placeholder, script in mapping.items():
                text = text.replace(placeholder, tool_cmds[script])
        _remove_existing(dest)
        with open(dest, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        print(f"[install] 命令    {dest}")

    print()
    print("[install] 完成。")
    for script in sorted(tool_cmds):
        print(f"[install] 命令前缀（{script}）：{tool_cmds[script]}")
    print("[install] 在 OpenCode 里输入 /ship 功能说明 或 /install 即可使用；")
    print(f"[install] 终端直跑：{tool_cmds['ship.py']} --help")
    print(f"[install]          {tool_cmds['install.py']} --help")
    print("[install] 修改仓库后重新运行 python install.py 即可更新。")
    return 0


def uninstall(config_dir: Path) -> int:
    tools_src = REPO_ROOT / "tools"
    commands_src = REPO_ROOT / "commands"
    tools_dst = config_dir / "tools"
    commands_dst = config_dir / "commands"

    removed = 0
    for src in sorted(tools_src.glob("*.py")):
        dest = tools_dst / src.name
        if dest.is_symlink() or dest.is_file():
            dest.unlink()
            print(f"[install] 已移除 {dest}")
            removed += 1
    for src in sorted(commands_src.glob("*.md")):
        dest = commands_dst / src.name
        if dest.is_symlink() or dest.is_file():
            dest.unlink()
            print(f"[install] 已移除 {dest}")
            removed += 1
    if removed == 0:
        print(f"[install] {config_dir} 下没有找到已安装的文件。")
    else:
        print(f"[install] 卸载完成，共移除 {removed} 个文件。")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    if sys.version_info < (3, 9):
        print("[install] 需要 Python 3.9 或更高版本。", file=sys.stderr)
        return 1

    parser = argparse.ArgumentParser(description="安装/卸载 opencode-toolkit 的全局命令与工具。")
    parser.add_argument("--copy", action="store_true", help="工具文件使用复制方式安装。")
    parser.add_argument("--link", action="store_true", help="工具文件使用软链接方式安装。")
    parser.add_argument("--uninstall", action="store_true", help="移除本工具集安装过的全局文件。")
    parser.add_argument("--config-dir", help="OpenCode 配置目录（默认 ~/.config/opencode 或 $XDG_CONFIG_HOME/opencode）。")
    args = parser.parse_args(argv)

    if args.copy and args.link:
        parser.error("--copy 与 --link 不能同时使用。")

    config_dir = Path(args.config_dir).expanduser() if args.config_dir else default_config_dir()

    if args.uninstall:
        return uninstall(config_dir)

    if args.copy:
        link = False
    elif args.link:
        link = True
    else:
        link = os.name != "nt"  # macOS/Linux 默认软链接，Windows 默认复制
    return install(config_dir, link)


if __name__ == "__main__":
    sys.exit(main())
