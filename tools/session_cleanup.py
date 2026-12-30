#!/usr/bin/env python3
"""session_cleanup - /ship 推送成功后的临时子会话倒计时清理（opencode-toolkit 辅助工具）。

只由 /ship 子会话在**推送成功**后调用；失败/取消时不会调用，会话保持打开。
默认行为：
  1. 立即启动脱离终端的后台 worker 并返回，不阻塞 AI 生成最终回复；
  2. worker 等待当前会话这一轮结束（进入 idle）；
  3. 留一个很短的安全缓冲（默认 2 秒，可用 SHIP_SESSION_KEEP_SECONDS 调整）；
  4. 缓冲期间会话收到新消息或重新变忙 → 取消删除，保留会话；
  5. 缓冲结束仍无新活动 → 执行 `opencode session delete <sessionID>`。

只使用 Python 标准库，支持 macOS / Windows / Linux，Python 3.9+。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_DELAY = 2.0
POLL_INTERVAL = 1.0
IDLE_TIMEOUT = 300.0
MAX_CONSECUTIVE_ERRORS = 3


class CleanupError(RuntimeError):
    pass


def _init_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def info(msg: str) -> None:
    print(f"[session-cleanup] {msg}", flush=True)


def warn(msg: str) -> None:
    print(f"[session-cleanup] 警告：{msg}", file=sys.stderr, flush=True)


def find_opencode() -> Optional[str]:
    env_bin = os.environ.get("OPENCODE_BIN", "").strip()
    if env_bin:
        candidate = Path(env_bin).expanduser()
        if candidate.is_file():
            return str(candidate)
        resolved = shutil.which(env_bin)
        if resolved:
            return resolved
    return shutil.which("opencode")


def delay_from_env() -> float:
    raw = os.environ.get("SHIP_SESSION_KEEP_SECONDS", "").strip()
    if not raw:
        return DEFAULT_DELAY
    try:
        value = float(raw)
        if value >= 0:
            return value
    except ValueError:
        pass
    warn(f"SHIP_SESSION_KEEP_SECONDS={raw!r} 无效，使用默认值 {DEFAULT_DELAY:g} 秒")
    return DEFAULT_DELAY


def _run_opencode(opencode: str, args: List[str], timeout: float = 15.0) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            [opencode, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CleanupError(f"执行 opencode {' '.join(args)} 失败：{exc}")


def _api_get_data(opencode: str, path: str) -> Any:
    proc = _run_opencode(opencode, ["api", "GET", path])
    if proc.returncode != 0:
        return None
    text = (proc.stdout or "").strip()
    if not text:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if isinstance(data, dict) and "data" in data:
        return data["data"]
    return data


def fetch_session(opencode: str, session_id: str) -> Optional[Dict[str, Any]]:
    try:
        data = _api_get_data(opencode, f"/api/session/{session_id}")
    except CleanupError:
        return None
    return data if isinstance(data, dict) else None


def fetch_messages(opencode: str, session_id: str) -> Optional[List[Any]]:
    try:
        data = _api_get_data(opencode, f"/api/session/{session_id}/message")
    except CleanupError:
        return None
    return data if isinstance(data, list) else None


def _time_ms(state: Dict[str, Any], key: str) -> int:
    times = state.get("time")
    if not isinstance(times, dict):
        return 0
    value = times.get(key)
    return int(value) if isinstance(value, (int, float)) else 0


def is_idle(state: Dict[str, Any]) -> bool:
    idle = _time_ms(state, "idle")
    busy = _time_ms(state, "busy")
    if idle <= 0:
        return False
    return busy == 0 or idle >= busy


def message_fingerprint(messages: List[Any]) -> Tuple[Tuple[Any, Any, Any], ...]:
    result = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        times = message.get("time")
        created = times.get("created") if isinstance(times, dict) else None
        result.append((message.get("id"), message.get("type"), created))
    return tuple(result)


def wait_until_idle(
    opencode: str,
    session_id: str,
    poll_interval: float,
    idle_timeout: float,
) -> Dict[str, Any]:
    start = time.monotonic()
    errors = 0
    while True:
        state = fetch_session(opencode, session_id)
        if state is not None and is_idle(state):
            return state
        if state is None:
            errors += 1
            if errors >= MAX_CONSECUTIVE_ERRORS:
                raise CleanupError("无法读取会话状态，已取消自动删除并保留会话。")
        else:
            errors = 0
        if time.monotonic() - start >= idle_timeout:
            raise CleanupError("等待会话空闲超时，已取消自动删除并保留会话。")
        time.sleep(max(0.01, poll_interval))


def countdown_allows_delete(
    opencode: str,
    session_id: str,
    delay: float,
    poll_interval: float,
) -> bool:
    """倒计时期间持续检查；出现新消息/会话重新变忙/接口异常时返回 False（保留会话）。"""
    messages = fetch_messages(opencode, session_id)
    if messages is None:
        raise CleanupError("无法读取会话消息，已取消自动删除并保留会话。")
    baseline = message_fingerprint(messages)

    deadline = time.monotonic() + max(0.0, delay)
    errors = 0
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(max(0.01, poll_interval), remaining))

        state = fetch_session(opencode, session_id)
        current_messages = fetch_messages(opencode, session_id)
        if state is None or current_messages is None:
            errors += 1
            if errors >= MAX_CONSECUTIVE_ERRORS:
                raise CleanupError("连续无法读取会话状态，已取消自动删除并保留会话。")
            continue
        errors = 0

        if not is_idle(state):
            info("倒计时期间会话重新变忙，取消自动删除并保留会话。")
            return False
        if message_fingerprint(current_messages) != baseline:
            info("倒计时期间检测到新消息，取消自动删除并保留会话。")
            return False


def delete_session(opencode: str, session_id: str) -> None:
    proc = _run_opencode(opencode, ["session", "delete", session_id], timeout=30.0)
    if proc.returncode != 0:
        detail = ((proc.stderr or "") + (proc.stdout or "")).strip()
        raise CleanupError(f"删除会话失败（exit {proc.returncode}）：{detail}")
    info(f"已自动关闭临时会话：{session_id}")


def run_worker(
    opencode: str,
    session_id: str,
    delay: float,
    poll_interval: float = POLL_INTERVAL,
    idle_timeout: float = IDLE_TIMEOUT,
) -> int:
    wait_until_idle(opencode, session_id, poll_interval, idle_timeout)
    if not countdown_allows_delete(opencode, session_id, delay, poll_interval):
        return 0
    delete_session(opencode, session_id)
    return 0


def schedule_worker(
    opencode: str,
    session_id: str,
    delay: float,
    poll_interval: float = POLL_INTERVAL,
    idle_timeout: float = IDLE_TIMEOUT,
) -> None:
    script = Path(__file__).resolve()
    cmd = [
        sys.executable,
        str(script),
        "--worker",
        "--session",
        session_id,
        "--delay",
        f"{delay:g}",
        "--poll",
        f"{poll_interval:g}",
        "--idle-timeout",
        f"{idle_timeout:g}",
    ]
    env = os.environ.copy()
    env["OPENCODE_BIN"] = opencode
    kwargs: Dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "env": env,
        "close_fds": True,
    }
    if os.name == "nt":
        flags = 0
        for name in ("DETACHED_PROCESS", "CREATE_NEW_PROCESS_GROUP", "CREATE_NO_WINDOW"):
            flags |= int(getattr(subprocess, name, 0) or 0)
        kwargs["creationflags"] = flags
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **kwargs)
    except OSError as exc:
        raise CleanupError(f"无法启动后台清理进程：{exc}")
    info(f"已安排临时会话清理：约 {delay:g} 秒后自动关闭（有新消息会保留会话）。")


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="session_cleanup",
        description="在 /ship 推送成功后给临时子会话安排倒计时自动关闭。",
    )
    parser.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID"), help="要清理的会话 ID（默认取 OPENCODE_SESSION_ID）。")
    parser.add_argument("--delay", type=float, help=f"倒计时秒数（默认 {DEFAULT_DELAY:g}，或环境变量 SHIP_SESSION_KEEP_SECONDS）。")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--poll", type=float, default=POLL_INTERVAL, help=argparse.SUPPRESS)
    parser.add_argument("--idle-timeout", type=float, default=IDLE_TIMEOUT, help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    _init_console()
    args = parse_args(argv)
    try:
        session_id = (args.session or "").strip()
        if not session_id:
            raise CleanupError("缺少会话 ID（未设置 OPENCODE_SESSION_ID），未安排自动清理。")
        delay = args.delay if args.delay is not None else delay_from_env()
        if delay < 0:
            raise CleanupError("--delay 不能为负数。")
        poll_interval = args.poll if args.poll and args.poll > 0 else POLL_INTERVAL
        idle_timeout = args.idle_timeout if args.idle_timeout and args.idle_timeout > 0 else IDLE_TIMEOUT
        opencode = find_opencode()
        if opencode is None:
            raise CleanupError("找不到 opencode 命令，未安排自动清理；会话将保留。")
        if args.worker:
            return run_worker(opencode, session_id, delay, poll_interval, idle_timeout)
        schedule_worker(opencode, session_id, delay, poll_interval, idle_timeout)
        return 0
    except CleanupError as exc:
        print(f"[session-cleanup] 错误：{exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
