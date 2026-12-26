#!/usr/bin/env python3
"""install - 构建并安装当前项目（macOS 应用 / Android 应用 / Web 单文件页面，opencode-toolkit 工具之一）。

只使用 Python 标准库，支持 macOS / Windows / Linux，Python 3.9+。

用法：
  install.py [项目] [flavor] [release] [clean] [选项]

行为：
  - 会话当前目录有 app.json：调用根目录 AppInstaller.app 构建到 apps/，成功后默认打开。
  - 会话当前目录有 gradlew / gradlew.bat（或 android/gradlew）：Gradle 构建 APK，
    adb 安装到设备并启动（支持 flavor、clean、无线设备重连）。
  - 会话当前目录有 web.json，或根目录有与目录同名的 <项目名>.html：Web 单文件页面，
    可选执行 web.json 的 build 命令，然后用系统默认浏览器打开入口文件（离线可用，无需本地服务器）。
  - 也支持在终端直接运行；详细选项见 --help。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

VERSION = "0.1.0"
IS_WINDOWS = os.name == "nt"
KEYWORDS = ("release", "clean")
MAX_LIST_APKS = 10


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
    print(f"[install] {msg}", flush=True)


def warn(msg: str) -> None:
    print(f"[install] 警告：{msg}", file=sys.stderr, flush=True)


class InstallError(RuntimeError):
    pass


def _decode(data) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data


def run_capture(
    cmd: Sequence[str],
    cwd: Optional[Path] = None,
    env: Optional[Dict[str, str]] = None,
    timeout: Optional[float] = None,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(c) for c in cmd],
        cwd=str(cwd) if cwd else None,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def run_stream(cmd: Sequence[str], cwd: Optional[Path] = None, env: Optional[Dict[str, str]] = None) -> int:
    """运行命令并把输出直接透传到终端，返回退出码；找不到命令时抛出 InstallError。"""
    try:
        return subprocess.run([str(c) for c in cmd], cwd=str(cwd) if cwd else None, env=env).returncode
    except OSError as exc:
        raise InstallError(f"无法执行 {cmd[0]}：{exc}")


# ---------------------------------------------------------------------------
# 项目识别
# ---------------------------------------------------------------------------

def gradle_dir_has_wrapper(path: Path) -> bool:
    return (path / "gradlew").is_file() or (path / "gradlew.bat").is_file()


def is_mac_project(path: Path) -> bool:
    return (path / "app.json").is_file()


def is_android_project(path: Path) -> bool:
    """项目根目录带 Gradle wrapper，或 android/ 子目录带 wrapper。"""
    return gradle_dir_has_wrapper(path) or gradle_dir_has_wrapper(path / "android")


WEB_MANIFEST = "web.json"
DEFAULT_WEB_ENTRY = "{project}.html"


def raw_web_manifest(path: Path) -> Optional[Dict[str, object]]:
    """读取 web.json；不存在返回 None，内容非法抛 InstallError。"""
    manifest = path / WEB_MANIFEST
    if not manifest.is_file():
        return None
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InstallError(f"{path.name}/web.json 不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise InstallError(f"{path.name}/web.json 顶层必须是对象")
    return data


def is_web_project(path: Path) -> bool:
    """根目录有 web.json，或存在与项目目录同名的单文件页面 <目录名>.html（不使用 index.html 约定）。"""
    if not path.is_dir():
        return False
    if (path / WEB_MANIFEST).is_file():
        return True
    return (path / f"{path.name}.html").is_file()


def web_display_name(project: Path, manifest: Optional[Dict[str, object]] = None) -> str:
    if manifest is None:
        try:
            manifest = raw_web_manifest(project) or {}
        except InstallError:
            manifest = {}
    name = manifest.get("name") if manifest else None
    if isinstance(name, str) and name.strip():
        return name.strip()
    return project.name


def web_entry_rel(project: Path, manifest: Optional[Dict[str, object]]) -> str:
    """入口相对路径：web.json 的 entry（{project} 可代表项目名），缺省为 <项目名>.html。"""
    entry = manifest.get("entry") if manifest else None
    if isinstance(entry, str) and entry.strip():
        return entry.strip().replace("{project}", project.name)
    return DEFAULT_WEB_ENTRY.replace("{project}", project.name)


def web_build_command(project: Path, manifest: Dict[str, object]) -> Optional[List[str]]:
    """web.json 的可选 build 命令：字符串或字符串数组；{python} -> 当前解释器，{project} -> 项目绝对路径。"""
    build = manifest.get("build")
    if build is None:
        return None
    if isinstance(build, str):
        parts = shlex.split(build, posix=not IS_WINDOWS)
    elif isinstance(build, list) and build and all(isinstance(x, str) for x in build):
        parts = list(build)
    else:
        raise InstallError(f"{project.name}/web.json 的 build 必须是字符串或非空字符串数组。")
    if not parts:
        return None
    return [
        x.replace("{python}", sys.executable).replace("{project}", str(project)).replace("{project_name}", project.name)
        for x in parts
    ]


def web_open_command(entry: Path) -> List[str]:
    """按平台给出用系统默认程序打开 HTML 文件的命令。"""
    target = str(entry)
    if IS_WINDOWS:
        return ["cmd", "/c", "start", "", target]
    if sys.platform == "darwin":
        return ["open", target]
    return ["xdg-open", target]


def detect_kind(path: Path) -> Optional[str]:
    if is_mac_project(path):
        return "mac"
    if is_android_project(path):
        return "android"
    if is_web_project(path):
        return "web"
    return None


def android_build_dir(project: Path) -> Path:
    if gradle_dir_has_wrapper(project):
        return project
    android_sub = project / "android"
    if gradle_dir_has_wrapper(android_sub):
        return android_sub
    return project


def find_project_upwards(start: Path) -> Optional[Path]:
    """从当前目录向上找最近的可安装项目目录（会话在当前项目或其任意子目录都能识别）。"""
    cur = start.resolve()
    for candidate in [cur, *cur.parents]:
        if detect_kind(candidate):
            return candidate
    return None


def find_git_root(start: Path) -> Optional[Path]:
    cur = start.resolve()
    for candidate in [cur, *cur.parents]:
        if (candidate / ".git").exists():
            return candidate
    return None


def find_workspace_root(start: Path) -> Path:
    return find_git_root(start) or start.resolve()


def find_explicit_project(token: str, cwd: Path) -> Optional[Tuple[Path, str]]:
    """把位置参数解析成已存在的项目目录；解析不到时返回 None（该参数会被当作 flavor）。"""
    raw = Path(token).expanduser()
    candidates: List[Path] = []
    if raw.is_absolute():
        candidates.append(raw)
    else:
        candidates.append(cwd / raw)
        for ancestor in [cwd, *cwd.parents]:
            candidates.append(ancestor / raw)
    seen = set()
    for candidate in candidates:
        try:
            key = str(candidate.resolve())
        except OSError:
            continue
        if key in seen:
            continue
        seen.add(key)
        if candidate.is_dir():
            kind = detect_kind(candidate)
            if kind:
                return candidate.resolve(), kind
    return None


def list_workspace_projects(cwd: Path) -> List[Tuple[Path, str]]:
    root = find_workspace_root(cwd)
    result: List[Tuple[Path, str]] = []
    if not root.is_dir():
        return result
    for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        kind = detect_kind(child)
        if kind:
            result.append((child, kind))
    return result


def read_mac_app_name(project: Path) -> Optional[str]:
    try:
        data = json.loads((project / "app.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    name = data.get("appName") if isinstance(data, dict) else None
    if isinstance(name, str) and name and "/" not in name and ":" not in name and not name.startswith("."):
        return name
    return None


def web_list_detail(project: Path) -> str:
    """--list / 候选列表里 Web 项目的说明：项目名 · 入口文件。"""
    try:
        manifest = raw_web_manifest(project) or {}
    except InstallError as exc:
        return f"web.json 无效：{exc}"
    return f"{web_display_name(project, manifest)} · {web_entry_rel(project, manifest)}"


def format_candidates(cwd: Path) -> str:
    projects = list_workspace_projects(cwd)
    if not projects:
        return "当前工作区没有可安装的项目（需要 app.json、gradlew / gradlew.bat，或 web.json / <项目名>.html）。"
    lines = ["当前工作区可安装的项目："]
    for path, kind in projects:
        if kind == "mac":
            detail = read_mac_app_name(path) or "app.json"
        elif kind == "web":
            detail = web_list_detail(path)
        else:
            detail = "Gradle"
        lines.append(f"  - {path.name}（{detail}）")
    return "\n".join(lines)


def parse_action_args(argv: Sequence[str]) -> Tuple[List[str], bool, bool]:
    """拆出位置参数以及 release / clean 关键字。"""
    remaining: List[str] = []
    is_release = False
    do_clean = False
    for item in argv:
        lower = item.lower()
        if lower == "release":
            is_release = True
        elif lower == "clean":
            do_clean = True
        else:
            remaining.append(item)
    return remaining, is_release, do_clean


def resolve_target(
    positionals: Sequence[str],
    cwd: Path,
) -> Tuple[Path, str, Optional[str]]:
    """返回 (项目目录, 类型 mac/android/web, flavor)。无项目参数时从 cwd 向上推断。"""
    rest = list(positionals)
    explicit: Optional[Tuple[Path, str]] = None
    if rest:
        explicit = find_explicit_project(rest[0], cwd)

    inferred = find_project_upwards(cwd)

    if explicit is not None:
        project, kind = explicit
        remaining = rest[1:]
    elif inferred is not None:
        project = inferred
        kind = detect_kind(inferred)
        assert kind is not None
        remaining = rest
    else:
        if rest:
            raise InstallError(
                f"找不到项目：{rest[0]}\n{format_candidates(cwd)}\n"
                "请在会话所在的项目目录里运行，或在参数最前面写项目名/路径。"
            )
        raise InstallError(
            "当前目录无法推断要安装的项目。\n"
            f"{format_candidates(cwd)}\n"
            "请进入某个项目目录再运行 /install，或带上项目名。"
        )

    flavor: Optional[str] = None
    if remaining:
        if len(remaining) > 1:
            raise InstallError(f"无法识别的参数：{' '.join(remaining)}（只支持一个 flavor）。")
        flavor = remaining[0]

    if kind == "android":
        project = android_build_dir(project)
    return project, kind, flavor


# ---------------------------------------------------------------------------
# 通用子进程辅助
# ---------------------------------------------------------------------------

def run_with_timeout(cmd: Sequence[str], seconds: float) -> Tuple[int, str]:
    try:
        proc = subprocess.Popen(
            [str(c) for c in cmd],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError:
        return 127, ""
    deadline = time.monotonic() + seconds
    while proc.poll() is None:
        if time.monotonic() >= deadline:
            proc.kill()
            try:
                proc.communicate(timeout=1)
            except Exception:
                pass
            return 124, ""
        time.sleep(0.1)
    out, _ = proc.communicate()
    return proc.returncode, out or ""


# ---------------------------------------------------------------------------
# macOS：委托给 MacProjects 根目录的 AppInstaller.app
# ---------------------------------------------------------------------------

def find_app_installer_root(project: Path) -> Optional[Path]:
    cur = project.resolve()
    for candidate in [cur, *cur.parents]:
        if (candidate / "AppInstaller.app").exists() or (candidate / "app-installer" / "scripts" / "build.sh").is_file():
            return candidate
    return None


def install_mac(
    project: Path,
    open_after: bool,
    dry_run: bool,
) -> int:
    if sys.platform != "darwin":
        raise InstallError("app.json 项目是 macOS 应用，只能在 macOS 上构建安装。")
    root = find_app_installer_root(project)
    if root is None:
        raise InstallError(
            f"找不到 AppInstaller.app 或 app-installer/scripts/build.sh（从 {project} 向上查找）。"
        )

    installer = root / "AppInstaller.app" / "Contents" / "MacOS" / "AppInstaller"
    build_script = root / "app-installer" / "scripts" / "build.sh"
    app_name = read_mac_app_name(project)
    app_path = root / "apps" / f"{app_name}.app" if app_name else None

    if dry_run:
        info(f"项目：{project}")
        info("类型：macOS 应用（app.json）")
        if not installer.exists() and build_script.is_file():
            info(f"安装器：{installer} 不存在，将先运行 {build_script}")
        info(f"构建：{installer} --build {project}")
        if app_path is not None:
            info(f"输出：{app_path}")
        info("打开：构建成功后默认打开" if open_after else "打开：--no-open，不自动打开")
        info("dry-run：未构建、未安装。")
        return 0

    if not installer.exists():
        if build_script.is_file():
            info(f"AppInstaller.app 不存在，先构建安装器：{build_script}")
            code = run_stream(["/bin/bash", str(build_script)], cwd=root)
            if code != 0:
                raise InstallError(f"构建 AppInstaller.app 失败（exit {code}）。")
        else:
            raise InstallError(f"找不到 AppInstaller.app：{installer}")

    info(f"构建并安装 macOS 应用：{project}")
    code = run_stream([str(installer), "--build", str(project)], cwd=root)
    if code != 0:
        raise InstallError(f"AppInstaller 构建失败（exit {code}）。")

    if app_path is None:
        warn("无法从 app.json 读取 appName，跳过自动打开。")
        return 0
    if not app_path.is_dir():
        warn(f"没有找到构建产物目录：{app_path}")
        return 0
    info(f"已安装：{app_path}")
    if open_after:
        proc = run_capture(["open", str(app_path)], cwd=root)
        if proc.returncode != 0:
            detail = (_decode(proc.stderr) or _decode(proc.stdout)).strip()
            warn(f"自动打开失败：{detail}")
        else:
            info(f"已打开：{app_path}")
    return 0


# ---------------------------------------------------------------------------
# Android：工具链发现
# ---------------------------------------------------------------------------

def find_java_home() -> Optional[Path]:
    windows = IS_WINDOWS
    candidates: List[Path] = []
    env_home = os.environ.get("JAVA_HOME")
    if env_home:
        candidates.append(Path(env_home))

    if sys.platform == "darwin":
        candidates.append(Path("/Applications/Android Studio.app/Contents/jbr/Contents/Home"))
        if os.path.exists("/usr/libexec/java_home"):
            try:
                proc = run_capture(["/usr/libexec/java_home", "-v", "17+"])
                if proc.returncode == 0 and proc.stdout.strip():
                    candidates.append(Path(proc.stdout.strip()))
            except OSError:
                pass
    elif windows:
        for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base = os.environ.get(var)
            if base:
                candidates.append(Path(base) / "Android" / "Android Studio" / "jbr")
                candidates.append(Path(base) / "Programs" / "Android Studio" / "jbr")
    else:
        candidates += [Path("/opt/android-studio/jbr"), Path("/usr/lib/jvm/default-java")]

    java_on_path = shutil.which("java")
    if java_on_path:
        candidates.append(Path(java_on_path).resolve().parent.parent)

    java_exe = "bin/java.exe" if windows else "bin/java"
    for candidate in candidates:
        if (candidate / java_exe).exists():
            return candidate
    return None


def _read_local_properties_sdk(project_dir: Path) -> Optional[Path]:
    local_props = project_dir / "local.properties"
    if not local_props.is_file():
        return None
    try:
        text = local_props.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        if key.strip() != "sdk.dir":
            continue
        value = value.strip().replace("\\:", ":").replace("\\\\", "\\")
        if value:
            return Path(value)
    return None


def find_android_sdk(project_dir: Path) -> Optional[Path]:
    env_home = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    candidates: List[Path] = []
    if env_home:
        candidates.append(Path(env_home))
    local_sdk = _read_local_properties_sdk(project_dir)
    if local_sdk is not None:
        candidates.append(local_sdk)
    home = Path.home()
    if sys.platform == "darwin":
        candidates.append(home / "Library" / "Android" / "sdk")
    elif IS_WINDOWS:
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidates.append(Path(local_app_data) / "Android" / "Sdk")
        candidates.append(home / "AppData" / "Local" / "Android" / "Sdk")
    else:
        candidates.append(home / "Android" / "Sdk")
    for candidate in candidates:
        if candidate and candidate.is_dir():
            return candidate
    return None


def find_adb(sdk: Path) -> Optional[str]:
    exe_name = "adb.exe" if IS_WINDOWS else "adb"
    env_adb = os.environ.get("ADB")
    if env_adb:
        candidate = Path(env_adb).expanduser()
        if candidate.is_file():
            return str(candidate)
        resolved = shutil.which(env_adb)
        if resolved:
            return resolved
    sdk_adb = sdk / "platform-tools" / exe_name
    if sdk_adb.is_file():
        return str(sdk_adb)
    on_path = shutil.which("adb")
    if on_path:
        return on_path
    return None


def build_env(java_home: Path, sdk: Path) -> Dict[str, str]:
    env = os.environ.copy()
    env["JAVA_HOME"] = str(java_home)
    java_bin = str(java_home / "bin")
    env["PATH"] = java_bin + os.pathsep + env.get("PATH", "")
    env["ANDROID_HOME"] = str(sdk)
    env["ANDROID_SDK_ROOT"] = str(sdk)
    return env


def gradle_task(build_type: str, flavor: Optional[str] = None) -> str:
    task = "assemble"
    if flavor:
        task += flavor[0].upper() + flavor[1:]
    task += "Release" if build_type.lower() == "release" else "Debug"
    return task


def gradle_command(project_dir: Path, tasks: Sequence[str], windows: Optional[bool] = None) -> List[str]:
    if windows is None:
        windows = IS_WINDOWS
    if windows:
        return ["cmd", "/c", "gradlew.bat", *tasks]
    return ["bash", "./gradlew", *tasks]


def pre_build_hook(project_dir: Path) -> Optional[Path]:
    hooks = project_dir / "hooks"
    if IS_WINDOWS:
        hook = hooks / "pre-build.bat"
    else:
        hook = hooks / "pre-build.sh"
    return hook if hook.is_file() else None


def hook_command(hook: Path, build_type: str, windows: Optional[bool] = None) -> List[str]:
    if windows is None:
        windows = IS_WINDOWS
    if windows and hook.suffix.lower() == ".bat":
        return ["cmd", "/c", str(hook), build_type]
    return ["bash", str(hook), build_type]


# ---------------------------------------------------------------------------
# Android：设备
# ---------------------------------------------------------------------------

def parse_adb_devices(output: str) -> Tuple[List[str], List[Tuple[str, str]]]:
    """解析 adb devices 输出，兼容带空格的 mDNS 序列号。返回 (已授权序列号, [(序列号, 状态)])。"""
    authorized: List[str] = []
    others: List[Tuple[str, str]] = []
    for raw in output.splitlines():
        line = raw.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        match = re.match(r"^(.*\S)\s+(\S+)$", line)
        if not match:
            continue
        serial, state = match.group(1).strip(), match.group(2)
        if state == "device":
            authorized.append(serial)
        else:
            others.append((serial, state))
    return authorized, others


def collect_devices(adb: str) -> Tuple[List[str], List[Tuple[str, str]]]:
    try:
        proc = run_capture([adb, "devices"])
    except OSError as exc:
        raise InstallError(f"无法执行 adb：{exc}")
    if proc.returncode != 0:
        detail = (_decode(proc.stderr) or _decode(proc.stdout)).strip()
        raise InstallError(f"adb devices 失败（exit {proc.returncode}）：{detail}")
    return parse_adb_devices(proc.stdout or "")


def mdns_reconnect(adb: str) -> bool:
    code, out = run_with_timeout([adb, "mdns", "services"], 5)
    addresses: List[str] = []
    for line in out.splitlines():
        if "_adb-tls-connect._tcp" not in line:
            continue
        parts = line.split()
        if not parts:
            continue
        address = parts[-1]
        if ":" in address and address not in addresses:
            addresses.append(address)
    if not addresses:
        return False
    connected = False
    for address in addresses:
        info(f"尝试无线重连：{address}")
        code, _ = run_with_timeout([adb, "connect", address], 8)
        if code == 0:
            connected = True
    if connected:
        time.sleep(1)
    return connected


def adb_device_state(adb: str, serial: str) -> str:
    try:
        proc = run_capture([adb, "-s", serial, "get-state"])
    except OSError:
        return ""
    if proc.returncode != 0:
        return ""
    return (proc.stdout or "").strip()


def choose_device(adb: str, preferred: Optional[str]) -> str:
    authorized, others = collect_devices(adb)
    if not authorized:
        info("没有已连接设备，尝试 adb mDNS 自动重连…")
        if mdns_reconnect(adb):
            authorized, others = collect_devices(adb)

    if not authorized:
        if others:
            lines = [f"  {serial} ({state})" for serial, state in others]
            raise InstallError(
                "没有已授权的设备。\n当前其它状态的设备：\n"
                + "\n".join(lines)
                + "\n请解锁手机并接受调试授权；如果已撤销授权，请重新配对。"
            )
        raise InstallError(
            "没有已授权设备连接。\n"
            "请先通过 USB 或无线调试连接设备（adb pair / adb connect）。\n"
            "如果手机之前连过，请解锁手机、重新打开无线调试后再运行。"
        )

    if preferred:
        if preferred in authorized:
            info(f"设备：{preferred}（指定）")
            return preferred
        lines = [f"  {serial}" for serial in authorized]
        raise InstallError(
            f"指定的设备未连接或未授权：{preferred}\n已授权设备：\n" + "\n".join(lines)
        )

    if len(authorized) == 1:
        info(f"设备：{authorized[0]}")
        return authorized[0]

    if sys.stdin.isatty():
        info(f"发现 {len(authorized)} 台设备：")
        for index, serial in enumerate(authorized, 1):
            print(f"  [{index}] {serial}", flush=True)
        try:
            choice = input(f"选择设备 [1-{len(authorized)}]: ").strip()
        except EOFError:
            choice = ""
        if not choice.isdigit() or not (1 <= int(choice) <= len(authorized)):
            raise InstallError("无效的设备选择。")
        selected = authorized[int(choice) - 1]
        info(f"已选择：{selected}")
        return selected

    lines = [f"  {serial}" for serial in authorized]
    raise InstallError(
        f"发现多台设备，请用 --device <serial> 指定（或设置 ADB_SERIAL）：\n" + "\n".join(lines)
    )


def ensure_device_after_build(adb: str, device: str, preferred: Optional[str]) -> str:
    if adb_device_state(adb, device) == "device":
        return device
    info("设备在构建期间断开，尝试 adb mDNS 自动重连…")
    mdns_reconnect(adb)
    authorized, _ = collect_devices(adb)
    if device in authorized:
        info(f"已重连设备：{device}")
        return device
    if preferred and preferred in authorized:
        info(f"已重连指定设备：{preferred}")
        return preferred
    if len(authorized) == 1:
        info(f"已重连设备：{authorized[0]}")
        return authorized[0]
    raise InstallError(
        f"设备已断开：{device}\n请解锁手机 / 重新打开无线调试后再运行。"
    )


# ---------------------------------------------------------------------------
# Android：APK / 应用信息
# ---------------------------------------------------------------------------

def _child_dir_ci(base: Path, name: str) -> Optional[Path]:
    if not base.is_dir():
        return None
    for child in base.iterdir():
        if child.is_dir() and child.name.lower() == name.lower():
            return child
    return None


def _newest_apk(paths: Sequence[Path]) -> Optional[Path]:
    if not paths:
        return None
    return max(paths, key=lambda p: (p.stat().st_mtime, p.name))


def find_apk(project_dir: Path, build_type: str, flavor: Optional[str] = None) -> Path:
    root = project_dir / "app" / "build" / "outputs" / "apk"
    if not root.is_dir():
        raise InstallError(f"找不到 APK 输出目录：{root}")
    bt = build_type.lower()
    flavor_l = flavor.lower() if flavor else None

    flavor_dirs = [
        d for d in root.iterdir()
        if d.is_dir() and d.name.lower() not in ("debug", "release")
    ]
    allow_exact = bool(flavor) or not flavor_dirs
    exact_dir: Optional[Path] = None
    if allow_exact:
        if flavor_l:
            flavor_dir = _child_dir_ci(root, flavor_l)
            if flavor_dir is not None:
                exact_dir = _child_dir_ci(flavor_dir, bt)
        else:
            exact_dir = _child_dir_ci(root, bt)
    if exact_dir is not None:
        exact_apks = [p for p in exact_dir.iterdir() if p.is_file() and p.suffix.lower() == ".apk"]
        newest = _newest_apk(exact_apks)
        if newest is not None:
            return newest

    all_apks = [p for p in root.rglob("*.apk") if p.is_file()]
    candidates: List[Path] = []
    for apk in all_apks:
        rel_parts = [part.lower() for part in apk.relative_to(root).parts]
        name_l = apk.name.lower()
        if bt not in name_l and not any(part == bt for part in rel_parts):
            continue
        if flavor_l:
            if not any(flavor_l in part for part in rel_parts) and flavor_l not in name_l:
                continue
        candidates.append(apk)

    if flavor_l and candidates:
        newest = _newest_apk(candidates)
        assert newest is not None
        return newest
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        shown = sorted(candidates, key=lambda p: p.stat().st_mtime, reverse=True)[:MAX_LIST_APKS]
        lines = [f"  {p}" for p in shown]
        raise InstallError(
            f"找到多个 {bt} APK，无法确定要安装哪一个：\n"
            + "\n".join(lines)
            + f"\n请指定 flavor，例如：install {project_dir.name} <flavor>"
        )
    raise InstallError(f"没有找到 {bt} APK：{root}")


def read_application_id(project_dir: Path) -> Optional[str]:
    for filename in ("build.gradle.kts", "build.gradle"):
        gradle_file = project_dir / "app" / filename
        if not gradle_file.is_file():
            continue
        text = gradle_file.read_text(encoding="utf-8", errors="replace")
        match = re.search(r'applicationId\s*(?:=\s*)?["\']([^"\']+)["\']', text)
        if match and "$" not in match.group(1):
            return match.group(1)
    return None


def list_flavors(project_dir: Path) -> List[str]:
    """从 app/build.gradle(.kts) 的 productFlavors 块里读取 flavor 名称（按声明顺序去重）。"""
    flavors: List[str] = []
    for filename in ("build.gradle.kts", "build.gradle"):
        gradle_file = project_dir / "app" / filename
        if not gradle_file.is_file():
            continue
        text = gradle_file.read_text(encoding="utf-8", errors="replace")
        match = re.search(r"productFlavors\s*\{", text)
        if not match:
            continue
        start = match.end() - 1
        depth = 0
        end = len(text)
        in_string: Optional[str] = None
        i = start
        while i < len(text):
            ch = text[i]
            if in_string:
                if ch == "\\":
                    i += 2
                    continue
                if ch == in_string:
                    in_string = None
            elif ch in ('"', "'"):
                in_string = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
            i += 1
        block = text[start:end]
        for m in re.finditer(r'create\(\s*["\']([^"\']+)["\']\s*\)', block):
            name = m.group(1)
            if name not in flavors:
                flavors.append(name)
        if not flavors:
            for m in re.finditer(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*\{", block, re.M):
                name = m.group(1)
                if name not in ("create", "getByName", "maybeCreate") and name not in flavors:
                    flavors.append(name)
    return flavors


def build_choices(project: Path, kind: str, flavor: Optional[str] = None) -> Dict[str, object]:
    display = project.parent.name if kind == "android" and project.name == "android" else project.name
    if kind == "mac":
        options = [
            {"value": "--no-open", "label": "--no-open", "description": "构建成功后不自动打开应用"},
            {"value": "--dry-run", "label": "--dry-run", "description": "只预览将执行的步骤，不实际构建或安装"},
        ]
        flavors: List[str] = []
    elif kind == "web":
        try:
            manifest = raw_web_manifest(project) or {}
        except InstallError:
            manifest = {}
        display = web_display_name(project, manifest)
        options = [
            {"value": "--no-open", "label": "--no-open", "description": "只构建，不自动用浏览器打开页面"},
            {"value": "--dry-run", "label": "--dry-run", "description": "只预览将执行的步骤，不实际构建或打开页面"},
        ]
        flavors = []
    else:
        options = [
            {"value": "release", "label": "release", "description": "构建 release 版本（默认 debug）"},
            {"value": "clean", "label": "clean", "description": "构建前先执行 Gradle clean"},
            {"value": "--no-launch", "label": "--no-launch", "description": "安装后不自动启动应用"},
            {"value": "--dry-run", "label": "--dry-run", "description": "只预览将执行的步骤，不实际构建或安装"},
        ]
        flavors = list_flavors(project)
    return {
        "project": display,
        "path": str(project),
        "kind": kind,
        "flavors": flavors,
        "options": options,
    }


def format_size(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size} B"


# ---------------------------------------------------------------------------
# Web：单文件页面（构建可选，然后用系统默认浏览器打开，不需要本地服务器）
# ---------------------------------------------------------------------------

def install_web(project: Path, open_after: bool, dry_run: bool) -> int:
    manifest = raw_web_manifest(project) or {}
    name = web_display_name(project, manifest)
    rel_entry = web_entry_rel(project, manifest)
    entry = (project / rel_entry).resolve()
    try:
        entry.relative_to(project.resolve())
    except ValueError as exc:
        raise InstallError(f"web.json 的 entry 必须位于项目目录内：{rel_entry}") from exc
    build_cmd = web_build_command(project, manifest)
    open_cmd = web_open_command(entry)

    info(f"项目：{name}（{project}）")
    info("类型：Web 单文件页面（<项目名>.html，离线可直接打开，不需要 --serve）")
    info(f"入口：{rel_entry}")
    if build_cmd:
        info(("[dry-run] 将执行构建：" if dry_run else "构建：") + " ".join(build_cmd))

    if dry_run:
        if not entry.is_file():
            warn(f"入口文件当前不存在：{entry}（真实执行时会先构建；若构建后仍不存在将报错）")
        if open_after:
            info("[dry-run] 将用系统默认浏览器打开：" + " ".join(open_cmd))
        else:
            info("[dry-run] --no-open：构建后不打开页面")
        info("[dry-run] 未执行构建、未打开页面。")
        return 0

    if build_cmd:
        try:
            proc = subprocess.run(build_cmd, cwd=str(project))
        except OSError as exc:
            raise InstallError(f"无法执行构建命令 {build_cmd[0]}：{exc}") from exc
        if proc.returncode != 0:
            raise InstallError(f"构建失败（退出码 {proc.returncode}），未打开页面。")

    if not entry.is_file():
        raise InstallError(f"找不到入口文件：{entry}（请确认 {rel_entry} 已构建/已提交，或修改 web.json 的 entry）。")

    size = entry.stat().st_size
    info(f"产物：{entry}（{format_size(size)}，单文件自包含）")
    if not open_after:
        info("已按 --no-open 跳过打开。")
        return 0

    try:
        proc = subprocess.run(open_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace")
    except OSError as exc:
        raise InstallError(f"无法调用 {open_cmd[0]} 打开页面：{exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip()
        raise InstallError(f"打开页面失败（{open_cmd[0]} 退出码 {proc.returncode}）{('：' + detail) if detail else ''}")
    info(f"已用系统默认浏览器打开：{entry}")
    return 0


# ---------------------------------------------------------------------------
# Android：主流程
# ---------------------------------------------------------------------------

def install_android(
    project_dir: Path,
    build_type: str,
    flavor: Optional[str],
    do_clean: bool,
    device_arg: Optional[str],
    no_launch: bool,
    dry_run: bool,
) -> int:
    task = gradle_task(build_type, flavor)
    hook = pre_build_hook(project_dir)
    tasks = [task]

    if dry_run:
        info(f"项目：{project_dir}")
        info("类型：Android（Gradle）")
        info(f"构建：{build_type}" + (f"（flavor: {flavor}）" if flavor else ""))
        if hook is not None:
            info(f"hook：{' '.join(hook_command(hook, build_type))}")
        if do_clean:
            info(f"清理：{' '.join(gradle_command(project_dir, ['clean']))}")
        info(f"Gradle：{' '.join(gradle_command(project_dir, tasks))}")
        info("设备：由 adb devices 自动选择（可用 --device <serial> 或 ADB_SERIAL 指定）")
        info(f"安装：adb -s <device> install -r {project_dir / 'app' / 'build' / 'outputs' / 'apk'} ...")
        if not no_launch:
            info("启动：adb -s <device> shell monkey -p <applicationId> -c android.intent.category.LAUNCHER 1")
        info("dry-run：未构建、未安装。")
        return 0

    java_home = find_java_home()
    if java_home is None:
        raise InstallError(
            "找不到可用的 JDK：请设置 JAVA_HOME，或安装 Android Studio（自带 JBR）。"
        )
    sdk = find_android_sdk(project_dir)
    if sdk is None:
        raise InstallError("找不到 Android SDK：请设置 ANDROID_HOME（例如 ~/Library/Android/sdk）。")
    adb = find_adb(sdk)
    if adb is None:
        raise InstallError("找不到 adb：请安装 Android SDK Platform-Tools，或设置 ADB 环境变量。")

    info(f"Java：{java_home}")
    info(f"SDK： {sdk}")
    info(f"adb： {adb}")

    preferred = device_arg or os.environ.get("ADB_SERIAL") or os.environ.get("ANDROID_SERIAL") or None

    info("[1/5] 检查设备连接…")
    device = choose_device(adb, preferred)

    info(f"[2/5] 构建 {task}…")
    if hook is not None:
        info(f"运行 hook：{hook}")
        code = run_stream(hook_command(hook, build_type), cwd=project_dir)
        if code != 0:
            raise InstallError(f"pre-build hook 失败（exit {code}）：{hook}")

    env = build_env(java_home, sdk)
    if do_clean:
        info("清理旧构建…")
        code = run_stream(gradle_command(project_dir, ["clean"]), cwd=project_dir, env=env)
        if code != 0:
            raise InstallError(f"Gradle clean 失败（exit {code}）。")

    code = run_stream(gradle_command(project_dir, tasks), cwd=project_dir, env=env)
    if code != 0:
        raise InstallError(f"Gradle 构建失败（exit {code}）。")

    device = ensure_device_after_build(adb, device, preferred)

    info("[3/5] 查找 APK…")
    apk = find_apk(project_dir, build_type, flavor)
    size = format_size(apk.stat().st_size)
    info(f"APK： {apk}")
    info(f"大小：{size}")

    info("[4/5] 安装 APK…")
    proc = run_capture([adb, "-s", device, "install", "-r", str(apk)], cwd=project_dir)
    output = (_decode(proc.stdout) + _decode(proc.stderr)).strip()
    if output:
        print(output, flush=True)
    if proc.returncode != 0:
        hint = ""
        if "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in output:
            hint = (
                "\n已安装的 App 使用了不同签名：请先手动卸载旧版本，然后再运行本命令。"
            )
        raise InstallError(f"APK 安装失败（exit {proc.returncode}）。{hint}")

    package_name: Optional[str] = None
    if not no_launch:
        info("[5/5] 启动应用…")
        package_name = read_application_id(project_dir)
        if not package_name:
            warn("无法从 app/build.gradle.kts 读取 applicationId，跳过自动启动。")
        else:
            proc = run_capture(
                [
                    adb, "-s", device, "shell", "monkey", "-p", package_name,
                    "-c", "android.intent.category.LAUNCHER", "1",
                ],
                cwd=project_dir,
            )
            if proc.returncode == 0:
                info(f"已启动：{package_name}")
            else:
                warn("自动启动应用失败。")
    else:
        info("[5/5] 已指定 --no-launch，跳过启动。")

    print()
    info("===== 完成 =====")
    info(f"项目： {project_dir}")
    info(f"构建： {build_type}" + (f"（flavor: {flavor}）" if flavor else ""))
    info(f"APK：  {apk}")
    info(f"设备： {device}")
    if package_name:
        info(f"应用： {package_name}")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="install",
        description=(
            "构建并安装当前项目（opencode-toolkit /install 的引擎）。\n"
            "当前目录有 app.json 时调用 AppInstaller 安装到 apps/ 并打开；\n"
            "有 Gradle wrapper 时构建 APK、安装到 Android 设备并启动；\n"
            "有 web.json 或 <项目名>.html 时按 web.json 可选构建，然后用系统默认浏览器打开单文件页面。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  install.py                      # 当前会话项目，debug\n"
            "  install.py release clean        # 当前 Android 项目 release 并先 clean\n"
            "  install.py YiTang lite          # 指定项目 + flavor（或仅 lite 作为当前项目 flavor）\n"
            "  install.py Metro3D --no-open    # Web 项目：只构建，不打开浏览器\n"
            "  install.py --device 192.168.1.23:37045\n"
            "  install.py --dry-run\n"
        ),
    )
    parser.add_argument("positionals", nargs="*", metavar="[项目] [flavor] [release] [clean]", help="项目名/路径（可省略）、flavor、release、clean。")
    parser.add_argument("--device", help="Android 设备序列号（也支持 ADB_SERIAL / ANDROID_SERIAL 环境变量）。")
    parser.add_argument("--dry-run", action="store_true", help="只显示将执行的构建/安装步骤，不实际执行。")
    parser.add_argument("--no-launch", action="store_true", help="Android 安装后不自动启动应用。")
    parser.add_argument("--open", dest="open_after", action="store_true", default=True, help="macOS / Web：构建成功后打开应用或页面（默认）。")
    parser.add_argument("--no-open", dest="open_after", action="store_false", help="macOS / Web：构建成功后不自动打开。")
    parser.add_argument("--list", action="store_true", help="列出当前工作区可安装的项目。")
    parser.add_argument("--choices", action="store_true", help="以 JSON 输出当前项目适用的可选参数和 flavor（供 /install 生成交互选项）。")
    parser.add_argument("--version", action="version", version=f"install {VERSION}")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    _init_console()
    args = parse_args(argv)
    cwd = Path.cwd()

    try:
        if args.list:
            projects = list_workspace_projects(cwd)
            if not projects:
                print(format_candidates(cwd), flush=True)
                return 0
            for path, kind in projects:
                if kind == "mac":
                    detail = read_mac_app_name(path) or "-"
                elif kind == "web":
                    detail = web_list_detail(path)
                else:
                    detail = "android"
                print(f"{path.name}\t{kind}\t{detail}", flush=True)
            return 0

        positionals, is_release, do_clean = parse_action_args(args.positionals)
        build_type = "release" if is_release else "debug"
        project, kind, flavor = resolve_target(positionals, cwd)

        if args.choices:
            print(json.dumps(build_choices(project, kind, flavor), ensure_ascii=False, indent=2), flush=True)
            return 0

        if kind == "mac":
            if flavor:
                raise InstallError(f"macOS 应用不支持 flavor 参数：{flavor}")
            return install_mac(project, args.open_after, args.dry_run)

        if kind == "web":
            if flavor:
                raise InstallError(f"Web 项目不支持 flavor 参数：{flavor}（只支持 --no-open / --dry-run）")
            if is_release or do_clean:
                raise InstallError("Web 项目不支持 release / clean 参数（只支持 --no-open / --dry-run）")
            return install_web(project, args.open_after, args.dry_run)

        return install_android(
            project,
            build_type,
            flavor,
            do_clean,
            args.device,
            args.no_launch,
            args.dry_run,
        )
    except InstallError as exc:
        print(f"[install] 错误：{exc}", file=sys.stderr, flush=True)
        return 1
    except KeyboardInterrupt:
        print("[install] 已取消。", file=sys.stderr, flush=True)
        return 130


if __name__ == "__main__":
    sys.exit(main())
