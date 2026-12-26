#!/usr/bin/env python3
"""ship - 提交当前仓库改动并推送（opencode-toolkit 工具之一）。

只使用 Python 标准库，支持 macOS / Windows / Linux，Python 3.9+。

流程：
  1. 检查仓库状态（合并/rebase 中、detached HEAD、分支不符等直接拒绝）
  2. 统计改动文件，拦截敏感文件与超大文件
  3. 运行仓库里的 .ship/check.py（如果存在）；失败则中止且不改动工作区
  4. git add -A -> git commit
  5. git fetch -> 落后时 rebase -> git push（无 upstream 时自动 -u），永不 force push
  6. --retry-push：不重新提交，只对已有本地提交重试 fetch/rebase/push

用法见 --help。
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

VERSION = "0.1.0"
DEFAULT_MAX_FILE_MB = 10
DEFAULT_NETWORK_TIMEOUT = 30  # git fetch/push 超时秒数，可用 SHIP_NETWORK_TIMEOUT 覆盖
MAX_PUSH_RETRIES = 1  # 推送被拒（远端刚有新提交）时，最多重新 fetch + rebase 再推一次


# ---------------------------------------------------------------------------
# 输出与子进程辅助
# ---------------------------------------------------------------------------

def _init_console() -> None:
    """尽量让 Windows 控制台按 UTF-8 输出中文。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def info(msg: str) -> None:
    print(f"[ship] {msg}", flush=True)


def warn(msg: str) -> None:
    print(f"[ship] 警告：{msg}", file=sys.stderr, flush=True)


def fail(msg: str) -> "ShipError":
    return ShipError(msg)


class ShipError(RuntimeError):
    pass


def _decode(data) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data


def _kill_process_tree(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        proc.kill()
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def run_capture(
    cmd: Sequence[str],
    cwd: Path,
    env: Optional[Dict[str, str]] = None,
    timeout: Optional[float] = None,
) -> subprocess.CompletedProcess:
    """运行命令并捕获输出（不抛异常，由调用方检查 returncode）。"""
    cmd_list = list(cmd)
    common = dict(
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if timeout is None:
        return subprocess.run(cmd_list, **common)

    popen_kwargs: Dict[str, object] = {}
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd_list, **common, **popen_kwargs)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        try:
            stdout, stderr = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout, stderr = proc.communicate()
        timeout_note = f"命令超时（{timeout:g} 秒）"
        stderr = f"{stderr.rstrip()}\n{timeout_note}" if stderr else timeout_note
        return subprocess.CompletedProcess(cmd_list, 124, stdout, stderr)
    return subprocess.CompletedProcess(cmd_list, proc.returncode, stdout, stderr)


def git(
    root: Path,
    *args: str,
    check: bool = True,
    env: Optional[Dict[str, str]] = None,
    timeout: Optional[float] = None,
) -> subprocess.CompletedProcess:
    proc = run_capture(["git", *args], cwd=root, env=env, timeout=timeout)
    if check and proc.returncode != 0:
        detail = (_decode(proc.stderr) or _decode(proc.stdout)).strip()
        raise ShipError(f"git {' '.join(args)} 失败（exit {proc.returncode}）：{detail}")
    return proc


def network_timeout() -> float:
    raw = os.environ.get("SHIP_NETWORK_TIMEOUT", "").strip()
    if raw:
        try:
            value = float(raw)
            if value > 0:
                return value
        except ValueError:
            warn(f"SHIP_NETWORK_TIMEOUT={raw!r} 无效，使用默认值 {DEFAULT_NETWORK_TIMEOUT} 秒")
    return float(DEFAULT_NETWORK_TIMEOUT)


def _show_process_failure(proc: subprocess.CompletedProcess) -> None:
    out = _decode(proc.stdout).strip()
    err = _decode(proc.stderr).strip()
    if out:
        print(out, file=sys.stderr)
    if err:
        print(err, file=sys.stderr)


# ---------------------------------------------------------------------------
# 仓库定位与状态
# ---------------------------------------------------------------------------

def find_repo_root() -> Path:
    proc = run_capture(["git", "rev-parse", "--show-toplevel"], cwd=Path.cwd())
    if proc.returncode != 0 or not proc.stdout.strip():
        raise ShipError("当前目录不在 Git 仓库中。")
    return Path(proc.stdout.strip()).resolve()


def git_path(root: Path, name: str) -> Path:
    proc = git(root, "rev-parse", "--git-path", name)
    p = Path(proc.stdout.strip())
    return p if p.is_absolute() else (root / p)


def ensure_clean_state(root: Path) -> None:
    for marker, label in (
        ("MERGE_HEAD", "merge"),
        ("CHERRY_PICK_HEAD", "cherry-pick"),
        ("REVERT_HEAD", "revert"),
        ("rebase-merge", "rebase"),
        ("rebase-apply", "rebase/am"),
    ):
        if git_path(root, marker).exists():
            raise ShipError(f"仓库正处于 {label} 过程中，请先完成或中止后再提交。")
    unmerged = git(root, "ls-files", "--unmerged").stdout.strip()
    if unmerged:
        raise ShipError("存在未解决的冲突文件，请先解决冲突。")


def current_branch(root: Path) -> str:
    proc = git(root, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    branch = proc.stdout.strip()
    if proc.returncode != 0 or not branch:
        raise ShipError("当前处于 detached HEAD，请先切回一个分支。")
    return branch


def ensure_remote(root: Path, remote: str) -> str:
    proc = git(root, "remote", "get-url", remote, check=False)
    if proc.returncode != 0 or not proc.stdout.strip():
        raise ShipError(f"找不到远端 {remote}（git remote -v 查看），可加 --no-push 只做本地提交。")
    return proc.stdout.strip()


# ---------------------------------------------------------------------------
# 改动文件
# ---------------------------------------------------------------------------

def collect_changed_files(root: Path) -> List[str]:
    """返回工作区相对路径列表（含未跟踪文件、重命名两侧路径），NUL 分隔避免中文/空格问题。"""
    proc = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    tokens = proc.stdout.split("\0")
    files: List[str] = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        i += 1
        if not token:
            continue
        xy, path = token[:2], token[3:]
        files.append(path)
        # 重命名/复制在 -z 输出中会多带一个原路径字段
        if "R" in xy or "C" in xy:
            if i < len(tokens) and tokens[i]:
                files.append(tokens[i])
                i += 1
    seen = set()
    ordered: List[str] = []
    for f in files:
        if f not in seen:
            seen.add(f)
            ordered.append(f)
    return ordered


# ---------------------------------------------------------------------------
# 敏感/超大文件拦截
# ---------------------------------------------------------------------------

BLOCKED_DIR_NAMES = {"keystore", "node_modules", "__pycache__", ".venv", "venv"}
BLOCKED_FILE_PATTERNS = (
    "*.p12", "*.pfx", "*.jks", "*.keystore", "*.mobileprovision", "*.p8",
    "*.apk", "*.aab", "*.ipa",
    "*.pyc", "*.pyo",
    "id_rsa*", "id_ed25519*", "id_ecdsa*", "id_dsa*",
    ".DS_Store", "Thumbs.db",
    "Desktop.ini",
)
# .env 允许提交的模板名
ENV_TEMPLATE_NAMES = {".env.example", ".env.sample", ".env.template", ".env.dist"}


def _path_parts(rel: str) -> List[str]:
    return [p for p in rel.replace("\\", "/").split("/") if p not in ("", ".")]


def is_blocked_path(rel: str) -> Optional[str]:
    parts = _path_parts(rel)
    if not parts:
        return None
    name = parts[-1]
    lower = name.lower()

    if any(part in BLOCKED_DIR_NAMES for part in parts[:-1]):
        return "敏感/生成目录"
    if "keystore" in parts and len(parts) > 1:
        return "与 keystore 目录相关的文件"
    if parts in ([".gradle"],) or ".gradle" in parts[:-1]:
        return "Gradle 本地缓存"
    if name in ("local.properties",):
        return "本地环境配置（可能含 SDK/密钥路径）"
    if lower == ".env" or (lower.startswith(".env.") and lower not in ENV_TEMPLATE_NAMES):
        return "环境变量文件（可能含密钥）"
    for pattern in BLOCKED_FILE_PATTERNS:
        if fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(lower, pattern):
            return "敏感文件或构建产物"
    return None


def check_files_safety(root: Path, files: Sequence[str], max_bytes: int) -> List[Tuple[str, str]]:
    problems: List[Tuple[str, str]] = []
    for rel in files:
        reason = is_blocked_path(rel)
        if reason:
            problems.append((rel, reason))
            continue
        path = root / rel
        try:
            if path.is_symlink() or not path.exists():
                continue
            size = path.stat().st_size
        except OSError:
            continue
        if size > max_bytes:
            problems.append((rel, f"文件过大（{size / (1024 * 1024):.1f} MiB > 上限 {max_bytes / (1024 * 1024):.1f} MiB）"))
    return problems


# ---------------------------------------------------------------------------
# 仓库检查钩子 .ship/check.py
# ---------------------------------------------------------------------------

def find_check_hook(root: Path) -> Optional[Path]:
    hook = root / ".ship" / "check.py"
    return hook if hook.is_file() else None


def run_check_hook(root: Path, hook: Path, files: Sequence[str], dry_run: bool) -> None:
    """执行仓库检查钩子。通过环境变量传递上下文，避免命令行长度限制：

    SHIP_FILES_FILE  包含改动文件 JSON 数组的临时文件路径（UTF-8）
    SHIP_REPO_ROOT   仓库根目录
    SHIP_DRY_RUN     "1" 表示试运行，钩子只应打印计划而不真正执行
    SHIP_BRANCH      当前分支名
    """
    fd, files_file = tempfile.mkstemp(prefix="ship-files-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(list(files), fh, ensure_ascii=False)
        env = os.environ.copy()
        env["SHIP_FILES_FILE"] = files_file
        env["SHIP_REPO_ROOT"] = str(root)
        env["SHIP_DRY_RUN"] = "1" if dry_run else "0"
        env["SHIP_BRANCH"] = current_branch(root)
        env["PYTHONUTF8"] = "1"
        info(f"运行仓库检查：.ship/check.py（{len(files)} 个改动文件）")
        proc = subprocess.run([sys.executable, str(hook)], cwd=str(root), env=env)
        if proc.returncode != 0:
            raise ShipError(f"仓库检查未通过（exit {proc.returncode}），已中止：未暂存、未提交、未推送。")
    finally:
        try:
            os.unlink(files_file)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# 提交与推送
# ---------------------------------------------------------------------------

def read_message(args: argparse.Namespace, dry_run: bool) -> Optional[str]:
    if args.message is not None and args.message_file is not None:
        raise ShipError("-m/--message 与 --message-file 只能二选一。")
    msg = None
    if args.message_file is not None:
        p = Path(args.message_file)
        if not p.is_file():
            raise ShipError(f"找不到提交信息文件：{p}")
        msg = p.read_text(encoding="utf-8")
    elif args.message is not None:
        msg = args.message
    if msg is None:
        if dry_run:
            return None
        raise ShipError("缺少提交信息，请用 -m \"提交信息\" 或 --message-file <文件> 提供。")
    msg = msg.strip()
    if not msg:
        raise ShipError("提交信息为空。")
    return msg


def stage_and_commit(root: Path, message: str) -> None:
    git(root, "add", "-A")
    staged = [p for p in git(root, "diff", "--cached", "--name-only", "-z").stdout.split("\0") if p]
    if not staged:
        raise ShipError("暂存后没有任何改动可提交。")
    info(f"暂存 {len(staged)} 个文件，提交信息：{message.splitlines()[0]}")
    proc = git(root, "commit", "-m", message, check=False)
    if proc.returncode != 0:
        _show_process_failure(proc)
        raise ShipError("git commit 失败，请查看上方输出。")


def _is_non_fast_forward(stderr_text: str) -> bool:
    low = stderr_text.lower()
    return any(s in low for s in ("rejected", "non-fast-forward", "fetch first", "failed to push some refs"))


def _rebase_onto(root: Path, upstream_ref: str) -> None:
    info(f"远端有新提交，rebase 到 {upstream_ref}")
    proc = git(root, "rebase", upstream_ref, check=False)
    if proc.returncode != 0:
        _show_process_failure(proc)
        git(root, "rebase", "--abort", check=False)
        raise ShipError(
            "自动 rebase 发生冲突，已中止 rebase。你的提交已保留在本地分支；"
            f"请手动执行 `git pull --rebase` 解决冲突后再 `git push`。"
        )


def push_branch(root: Path, remote: str, branch: str) -> str:
    """fetch + 必要时 rebase + push。返回推送结果描述。"""
    remote_ref = f"refs/remotes/{remote}/{branch}"

    timeout = network_timeout()

    def sync() -> None:
        proc = git(root, "fetch", remote, check=False, timeout=timeout)
        if proc.returncode != 0:
            _show_process_failure(proc)
            raise ShipError(
                f"git fetch {remote} 失败（网络或凭证问题，超时 {timeout:g} 秒）。提交已保留在本地；"
                "打开 VPN 或恢复网络后可运行 ship.py --retry-push 重试推送。"
            )
        has_remote_branch = git(root, "rev-parse", "--verify", "--quiet", remote_ref, check=False).returncode == 0
        if has_remote_branch:
            behind = git(root, "rev-list", "--count", f"HEAD..{remote_ref}").stdout.strip()
            if behind and int(behind) > 0:
                _rebase_onto(root, remote_ref)

    sync()
    last_err = ""
    for attempt in range(MAX_PUSH_RETRIES + 1):
        proc = git(root, "push", "--set-upstream", remote, f"HEAD:{branch}", check=False, timeout=timeout)
        if proc.returncode == 0:
            return f"已推送到 {remote}/{branch}"
        last_err = _decode(proc.stderr) or _decode(proc.stdout)
        if attempt < MAX_PUSH_RETRIES and _is_non_fast_forward(last_err):
            info("push 被远端拒绝（远端可能刚有新提交），重新同步后再试一次…")
            sync()
            continue
        break
    print(last_err.strip(), file=sys.stderr)
    raise ShipError(
        "git push 失败，提交已保留在本地。请查看上方错误；如为网络问题，"
        "打开 VPN 后运行 ship.py --retry-push 重试推送；如为远端新提交，可先手动 `git pull --rebase` 后重试。"
    )


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="ship",
        description="检查改动、提交并推送当前 Git 仓库（opencode-toolkit /ship 的引擎）。",
    )
    parser.add_argument("-m", "--message", help="提交信息（可多行）。")
    parser.add_argument("--message-file", help="从 UTF-8 文件读取提交信息（避免 shell 引号转义问题）。")
    parser.add_argument("--dry-run", action="store_true", help="只显示改动、将运行的检查和提交信息，不暂存、不提交、不推送。")
    parser.add_argument("--skip-checks", action="store_true", help="跳过 .ship/check.py 检查。")
    parser.add_argument("--branch", help="要求当前分支必须等于该名称，否则中止。")
    parser.add_argument("--remote", default="origin", help="远端名称（默认 origin）。")
    parser.add_argument("--no-push", action="store_true", help="只提交到本地，不 fetch/rebase/push。")
    parser.add_argument("--retry-push", action="store_true", help="不重新提交，只对已有本地提交重新 fetch/rebase/push（推送失败重试用）。")
    parser.add_argument("--max-file-mb", type=float, default=DEFAULT_MAX_FILE_MB, help=f"单文件大小上限，单位 MiB（默认 {DEFAULT_MAX_FILE_MB}）。")
    parser.add_argument("--version", action="version", version=f"ship {VERSION}")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    _init_console()
    args = parse_args(argv)
    max_bytes = int(args.max_file_mb * 1024 * 1024)

    try:
        root = find_repo_root()
        ensure_clean_state(root)
        branch = current_branch(root)
        if args.branch and branch != args.branch:
            raise ShipError(f"当前分支是 {branch}，但要求 --branch {args.branch}，已中止。")

        if args.retry_push:
            if args.message or args.message_file or args.dry_run or args.no_push:
                raise ShipError("--retry-push 不能与 -m/--message-file/--dry-run/--no-push 同时使用。")
            ensure_remote(root, args.remote)
            info(f"重试推送已有提交：{branch} → {args.remote}")
            result = push_branch(root, args.remote, branch)
            final_hash = git(root, "rev-parse", "--short", "HEAD").stdout.strip()
            info(f"{result}（{final_hash}）")
            return 0

        if not args.no_push:
            ensure_remote(root, args.remote)

        message = read_message(args, args.dry_run)
        files = collect_changed_files(root)
        if not files:
            raise ShipError("工作区没有可提交的改动。")

        problems = check_files_safety(root, files, max_bytes)
        if problems:
            lines = [f"  - {rel}：{why}" for rel, why in problems]
            raise ShipError(
                "发现不应提交的文件，已中止：\n"
                + "\n".join(lines)
                + "\n请先调整 .gitignore 或手动移除这些文件；不要用 --no-verify 之类的办法绕过。"
            )

        hook = find_check_hook(root)
        if args.dry_run:
            info(f"仓库：{root}")
            info(f"分支：{branch}（远端 {args.remote}）")
            info(f"改动文件（{len(files)}）：")
            for f in files:
                print(f"  - {f}")
            if args.skip_checks or hook is None:
                info("检查：跳过" if args.skip_checks else "检查：未发现 .ship/check.py，将跳过检查")
            else:
                run_check_hook(root, hook, files, dry_run=True)
            info(f"提交信息：{message if message else '（未提供；由 /ship 生成）'}")
            info("dry-run：未暂存、未提交、未推送。")
            return 0

        if not args.skip_checks:
            if hook is not None:
                run_check_hook(root, hook, files, dry_run=False)
                # 检查过程可能生成文件，重新统计并复查一遍
                files = collect_changed_files(root)
                if not files:
                    raise ShipError("检查完成后工作区没有可提交的改动。")
                problems = check_files_safety(root, files, max_bytes)
                if problems:
                    lines = [f"  - {rel}：{why}" for rel, why in problems]
                    raise ShipError("检查后出现不应提交的文件，已中止：\n" + "\n".join(lines))
            else:
                warn("未发现 .ship/check.py，跳过仓库检查（可用 --skip-checks 关闭本提示）。")

        assert message is not None
        stage_and_commit(root, message)
        commit_hash = git(root, "rev-parse", "--short", "HEAD").stdout.strip()
        info(f"已提交：{commit_hash} {message.splitlines()[0]}")

        if args.no_push:
            info("--no-push：未推送。")
            return 0

        result = push_branch(root, args.remote, branch)
        final_hash = git(root, "rev-parse", "--short", "HEAD").stdout.strip()
        info(f"{result}（{final_hash}）")
        return 0
    except ShipError as exc:
        print(f"[ship] 错误：{exc}", file=sys.stderr, flush=True)
        return 1
    except KeyboardInterrupt:
        print("[ship] 已取消。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
