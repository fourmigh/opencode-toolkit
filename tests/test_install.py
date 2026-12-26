#!/usr/bin/env python3
"""opencode-toolkit 自测：验证 tools/install.py 的项目识别、参数解析、APK 查找与假工具链端到端流程。

运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Dict, List, Optional
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALL_TOOL = REPO_ROOT / "tools" / "install.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("opencode_install_tool", INSTALL_TOOL)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


install_tool = _load_module()


def _base_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    for key in ("ADB_SERIAL", "ANDROID_SERIAL", "ADB", "ANDROID_HOME", "ANDROID_SDK_ROOT", "JAVA_HOME"):
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def _run(cmd: List[str], cwd: Path, env: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env or _base_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _touch(path: Path, content: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _make_workspace(base: Path) -> Path:
    root = base / "workspace"
    root.mkdir()
    # Mac 项目
    mac_project = root / "eye-mouse"
    mac_project.mkdir()
    _touch(mac_project / "app.json", '{"appName": "EyeMouse", "bundleId": "com.example.eye"}')
    # Android 项目
    android_project = root / "YiTang"
    _touch(android_project / "gradlew", "#!/bin/sh\n")
    _touch(android_project / "app" / "build.gradle.kts", 'android { defaultConfig { applicationId = "org.example.yitang" } }\n')
    # 嵌套 android/ 子目录的项目
    nested = root / "WalletLoginDemo"
    _touch(nested / "android" / "gradlew", "#!/bin/sh\n")
    return root


class ResolveAndArgsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="install-test-")
        self.base = Path(self._tmp.name)
        self.root = _make_workspace(self.base)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_cwd_project_inferred(self) -> None:
        project, kind, flavor = install_tool.resolve_target([], self.root / "YiTang")
        self.assertEqual(project, (self.root / "YiTang").resolve())
        self.assertEqual(kind, "android")
        self.assertIsNone(flavor)

    def test_cwd_subdirectory_inferred(self) -> None:
        sub = self.root / "YiTang" / "app" / "src" / "main"
        sub.mkdir(parents=True)
        project, kind, flavor = install_tool.resolve_target([], sub)
        self.assertEqual(project, (self.root / "YiTang").resolve())
        self.assertEqual(kind, "android")

    def test_flavor_without_project_name(self) -> None:
        project, kind, flavor = install_tool.resolve_target(["lite"], self.root / "YiTang")
        self.assertEqual(project, (self.root / "YiTang").resolve())
        self.assertEqual(kind, "android")
        self.assertEqual(flavor, "lite")

    def test_action_args_release_clean(self) -> None:
        positionals, is_release, do_clean = install_tool.parse_action_args(["lite", "RELEASE", "clean"])
        self.assertEqual(positionals, ["lite"])
        self.assertTrue(is_release)
        self.assertTrue(do_clean)

    def test_explicit_project_from_workspace_root(self) -> None:
        project, kind, flavor = install_tool.resolve_target(["YiTang", "lite"], self.root)
        self.assertEqual(project, (self.root / "YiTang").resolve())
        self.assertEqual(kind, "android")
        self.assertEqual(flavor, "lite")

    def test_explicit_mac_project_from_android_session(self) -> None:
        project, kind, flavor = install_tool.resolve_target(["eye-mouse"], self.root / "YiTang")
        self.assertEqual(project, (self.root / "eye-mouse").resolve())
        self.assertEqual(kind, "mac")
        self.assertIsNone(flavor)

    def test_nested_android_subdir_resolved(self) -> None:
        project, kind, flavor = install_tool.resolve_target([], self.root / "WalletLoginDemo")
        self.assertEqual(project, (self.root / "WalletLoginDemo" / "android").resolve())
        self.assertEqual(kind, "android")

    def test_decide_from_android_subdir(self) -> None:
        sub = self.root / "WalletLoginDemo" / "android" / "app" / "src"
        sub.mkdir(parents=True)
        project, kind, flavor = install_tool.resolve_target([], sub)
        self.assertEqual(project, (self.root / "WalletLoginDemo" / "android").resolve())
        self.assertEqual(kind, "android")

    def test_workspace_root_without_project_lists_candidates(self) -> None:
        with self.assertRaises(install_tool.InstallError) as ctx:
            install_tool.resolve_target([], self.root)
        message = str(ctx.exception)
        self.assertIn("eye-mouse", message)
        self.assertIn("YiTang", message)
        self.assertIn("WalletLoginDemo", message)

    def test_unknown_project_at_root_errors(self) -> None:
        with self.assertRaises(install_tool.InstallError) as ctx:
            install_tool.resolve_target(["NotAProject"], self.root)
        self.assertIn("找不到项目", str(ctx.exception))

    def test_multiple_flavors_rejected(self) -> None:
        with self.assertRaises(install_tool.InstallError) as ctx:
            install_tool.resolve_target(["lite", "full"], self.root / "YiTang")
        self.assertIn("flavor", str(ctx.exception))

    def test_list_workspace_projects(self) -> None:
        names = [p.name for p, _ in install_tool.list_workspace_projects(self.root)]
        self.assertEqual(names, ["eye-mouse", "WalletLoginDemo", "YiTang"])


class AndroidHelpersTests(unittest.TestCase):
    def test_gradle_task_names(self) -> None:
        self.assertEqual(install_tool.gradle_task("debug"), "assembleDebug")
        self.assertEqual(install_tool.gradle_task("release"), "assembleRelease")
        self.assertEqual(install_tool.gradle_task("debug", "lite"), "assembleLiteDebug")
        self.assertEqual(install_tool.gradle_task("release", "full"), "assembleFullRelease")

    def test_gradle_command_platform(self) -> None:
        project = Path("/tmp/project")
        self.assertEqual(
            install_tool.gradle_command(project, ["assembleDebug"], windows=True),
            ["cmd", "/c", "gradlew.bat", "assembleDebug"],
        )
        self.assertEqual(
            install_tool.gradle_command(project, ["assembleDebug"], windows=False),
            ["bash", "./gradlew", "assembleDebug"],
        )

    def test_hook_command_platform(self) -> None:
        bat = Path(r"C:\proj\hooks\pre-build.bat")
        sh = Path("/proj/hooks/pre-build.sh")
        self.assertEqual(
            install_tool.hook_command(bat, "debug", windows=True),
            ["cmd", "/c", str(bat), "debug"],
        )
        self.assertEqual(
            install_tool.hook_command(sh, "release", windows=False),
            ["bash", str(sh), "release"],
        )

    def test_parse_adb_devices_with_spaced_mdns_serial(self) -> None:
        output = (
            "List of devices attached\n"
            "adb-ABCDEF (2)._adb-tls-connect._tcp\tdevice\n"
            "192.168.1.23:37045\tdevice\n"
            "unauth123\tunauthorized\n"
            "offline999\toffline\n"
            "\n"
        )
        authorized, others = install_tool.parse_adb_devices(output)
        self.assertEqual(authorized, ["adb-ABCDEF (2)._adb-tls-connect._tcp", "192.168.1.23:37045"])
        self.assertEqual(others, [("unauth123", "unauthorized"), ("offline999", "offline")])

    def test_read_local_properties_sdk_unescapes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            _touch(project / "local.properties", "# comment\nsdk.dir=C\\:\\\\Android\\\\Sdk\n")
            sdk = install_tool._read_local_properties_sdk(project)
            self.assertEqual(sdk, Path("C:\\Android\\Sdk"))

    def test_read_application_id_kts_and_groovy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            _touch(project / "app" / "build.gradle.kts", 'defaultConfig {\n  applicationId = "org.example.kts"\n}\n')
            self.assertEqual(install_tool.read_application_id(project), "org.example.kts")
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            _touch(project / "app" / "build.gradle", "android { defaultConfig { applicationId 'org.example.groovy' } }\n")
            self.assertEqual(install_tool.read_application_id(project), "org.example.groovy")
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            _touch(project / "app" / "build.gradle.kts", 'namespace = "org.example.none"\n')
            self.assertIsNone(install_tool.read_application_id(project))

    def test_find_apk_exact_debug_picks_newest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            apk_dir = project / "app" / "build" / "outputs" / "apk" / "debug"
            old = _touch(apk_dir / "old.apk", "old")
            new = _touch(apk_dir / "new.apk", "new")
            os.utime(old, (time.time() - 100, time.time() - 100))
            self.assertEqual(install_tool.find_apk(project, "debug"), new)

    def test_find_apk_flavor_exact_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            apk_dir = project / "app" / "build" / "outputs" / "apk" / "lite" / "release"
            apk = _touch(apk_dir / "app-lite-release.apk", "apk")
            self.assertEqual(install_tool.find_apk(project, "release", "lite"), apk)

    def test_find_apk_without_flavor_user_when_flavor_dirs_exist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            root = project / "app" / "build" / "outputs" / "apk"
            apk = _touch(root / "full" / "debug" / "app-full-debug.apk", "apk")
            self.assertEqual(install_tool.find_apk(project, "debug"), apk)

    def test_find_apk_ambiguous_requires_flavor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            root = project / "app" / "build" / "outputs" / "apk"
            _touch(root / "full" / "debug" / "app-full-debug.apk", "a")
            _touch(root / "lite" / "debug" / "app-lite-debug.apk", "b")
            with self.assertRaises(install_tool.InstallError) as ctx:
                install_tool.find_apk(project, "debug")
            self.assertIn("flavor", str(ctx.exception))
            selected = install_tool.find_apk(project, "debug", "lite")
            self.assertEqual(selected.name, "app-lite-debug.apk")

    def test_find_apk_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            (project / "app" / "build" / "outputs" / "apk").mkdir(parents=True)
            with self.assertRaises(install_tool.InstallError):
                install_tool.find_apk(project, "release")

    def test_list_flavors_kts_and_groovy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            _touch(
                project / "app" / "build.gradle.kts",
                "android {\n"
                "    productFlavors {\n"
                '        create("full") {\n'
                '            dimension = "sdk"\n'
                '            buildConfigField("boolean", "X", "true")\n'
                "        }\n"
                '        create("lite") {\n'
                '            buildConfigField("boolean", "X", "false")\n'
                "        }\n"
                "    }\n"
                "}\n",
            )
            self.assertEqual(install_tool.list_flavors(project), ["full", "lite"])
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            _touch(
                project / "app" / "build.gradle",
                "android {\n  productFlavors {\n    free {\n      applicationIdSuffix '.free'\n    }\n    paid {\n    }\n  }\n}\n",
            )
            self.assertEqual(install_tool.list_flavors(project), ["free", "paid"])

    def test_cli_choices_android_with_flavors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = _make_workspace(Path(tmp)) / "YiTang"
            _touch(
                project / "app" / "build.gradle.kts",
                'android { defaultConfig { applicationId = "org.example.yitang" }\n'
                '  productFlavors { create("full") {}; create("lite") {} }\n}\n',
            )
            proc = _run([sys.executable, str(INSTALL_TOOL), "--choices"], cwd=project)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["project"], "YiTang")
            self.assertEqual(data["kind"], "android")
            self.assertEqual(data["flavors"], ["full", "lite"])
            values = [o["value"] for o in data["options"]]
            self.assertEqual(values, ["release", "clean", "--no-launch", "--dry-run"])

    def test_cli_choices_mac(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = _make_workspace(Path(tmp)) / "eye-mouse"
            proc = _run([sys.executable, str(INSTALL_TOOL), "--choices"], cwd=project)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["project"], "eye-mouse")
            self.assertEqual(data["kind"], "mac")
            self.assertEqual(data["flavors"], [])
            self.assertEqual([o["value"] for o in data["options"]], ["--no-open", "--dry-run"])

    def test_cli_choices_nested_android_uses_parent_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = _make_workspace(Path(tmp)) / "WalletLoginDemo"
            proc = _run([sys.executable, str(INSTALL_TOOL), "--choices"], cwd=project)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["project"], "WalletLoginDemo")
            self.assertTrue(data["path"].endswith("WalletLoginDemo" + os.sep + "android"))

    def test_cli_dry_run_android(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = _make_workspace(Path(tmp)) / "YiTang"
            proc = _run([sys.executable, str(INSTALL_TOOL), "lite", "release", "clean", "--dry-run"], cwd=project)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("assembleLiteRelease", proc.stdout)
            self.assertIn("dry-run", proc.stdout)

    def test_cli_dry_run_mac(self) -> None:
        if sys.platform != "darwin":
            self.skipTest("macOS 分支只在 macOS 上可用")
        with tempfile.TemporaryDirectory() as tmp:
            project = _make_workspace(Path(tmp)) / "eye-mouse"
            _touch(project.parent / "app-installer" / "scripts" / "build.sh", "#!/bin/sh\n")
            proc = _run([sys.executable, str(INSTALL_TOOL), "--dry-run"], cwd=project)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("AppInstaller", proc.stdout)
            self.assertIn("EyeMouse.app", proc.stdout)


class WebProjectTests(unittest.TestCase):
    """Web 单文件页面：识别规则（<项目名>.html / web.json，不认 index.html）、选项、构建与打开流程。"""

    def _write_executable(self, path: Path, content: str) -> Path:
        _touch(path, content)
        path.chmod(0o755)
        return path

    def _make_web_env(self, base: Path) -> Dict[str, str]:
        """伪造系统打开命令（open / xdg-open），把收到的参数记到 open.log。"""
        fakebin = base / "bin"
        for name in ("open", "xdg-open"):
            self._write_executable(fakebin / name, '#!/bin/sh\necho "$@" >> "$FAKE_OPEN_LOG"\n')
        return _base_env({"PATH": str(fakebin) + os.pathsep + os.environ.get("PATH", ""), "FAKE_OPEN_LOG": str(base / "open.log")})

    def test_detection_uses_project_name_not_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            metro = root / "Metro3D"
            _touch(metro / "Metro3D.html", "<!DOCTYPE html><html></html>")
            self.assertEqual(install_tool.detect_kind(metro), "web")
            project, kind, flavor = install_tool.resolve_target([], metro)
            self.assertEqual(project, metro.resolve())
            self.assertEqual(kind, "web")
            self.assertIsNone(flavor)
            # 子目录也能向上识别
            sub = metro / "src" / "ui"
            sub.mkdir(parents=True)
            self.assertEqual(install_tool.resolve_target([], sub)[1], "web")
            # 只有 index.html（没有同名 html、没有 web.json）不识别为 Web 项目
            legacy = root / "Legacy"
            _touch(legacy / "index.html", "<!DOCTYPE html><html></html>")
            self.assertIsNone(install_tool.detect_kind(legacy))
            self.assertNotIn("Legacy", [p.name for p, _ in install_tool.list_workspace_projects(root)])

    def test_web_json_manifest_detected_with_custom_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "Demo"
            _touch(project / "web.json", '{"name": "Demo Lab", "entry": "app/Demo.html"}')
            _touch(project / "app" / "Demo.html", "<!DOCTYPE html><html></html>")
            self.assertEqual(install_tool.detect_kind(project), "web")
            self.assertEqual(install_tool.web_display_name(project), "Demo Lab")
            self.assertEqual(install_tool.web_entry_rel(project, {"entry": "app/{project}.html"}), "app/Demo.html")

    def test_web_choices_and_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "WebProjects"
            project = root / "Metro3D"
            _touch(project / "Metro3D.html", "<!DOCTYPE html><html></html>")
            _touch(project / "web.json", '{"name": "Metro3D", "entry": "Metro3D.html", "build": ["{python}", "build.py"]}')
            proc = _run([sys.executable, str(INSTALL_TOOL), "--choices"], cwd=project)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["project"], "Metro3D")
            self.assertEqual(data["kind"], "web")
            self.assertEqual(data["flavors"], [])
            self.assertEqual([o["value"] for o in data["options"]], ["--no-open", "--dry-run"])

            proc = _run([sys.executable, str(INSTALL_TOOL), "--list"], cwd=root)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            lines = [line.split("\t") for line in proc.stdout.strip().splitlines()]
            self.assertIn(["Metro3D", "web", "Metro3D · Metro3D.html"], lines)

            # 在工作区根目录显式指定项目名也能解析
            project_dir, kind, _ = install_tool.resolve_target(["Metro3D"], root)
            self.assertEqual((project_dir.name, kind), ("Metro3D", "web"))

    def test_web_build_command_substitution(self) -> None:
        project = Path("/tmp/WebProjects/Metro3D")
        cmd = install_tool.web_build_command(
            project,
            {"build": ["{python}", "{project}/build.py", "{project_name}"]},
        )
        self.assertEqual(cmd, [sys.executable, "/tmp/WebProjects/Metro3D/build.py", "Metro3D"])
        with self.assertRaises(install_tool.InstallError):
            install_tool.web_build_command(project, {"build": []})

    def test_web_open_command_per_platform(self) -> None:
        entry = Path("/tmp/WebProjects/Metro3D/Metro3D.html")
        with mock.patch.object(install_tool, "IS_WINDOWS", True):
            self.assertEqual(install_tool.web_open_command(entry), ["cmd", "/c", "start", "", str(entry)])
        with mock.patch.object(install_tool, "IS_WINDOWS", False), mock.patch.object(install_tool.sys, "platform", "darwin"):
            self.assertEqual(install_tool.web_open_command(entry), ["open", str(entry)])
        with mock.patch.object(install_tool, "IS_WINDOWS", False), mock.patch.object(install_tool.sys, "platform", "linux"):
            self.assertEqual(install_tool.web_open_command(entry), ["xdg-open", str(entry)])

    def test_cli_dry_run_web_does_not_build_or_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            project = base / "WebProjects" / "Metro3D"
            _touch(project / "Metro3D.html", "<!DOCTYPE html><html></html>")
            _touch(
                project / "web.json",
                '{"name": "Metro3D", "entry": "Metro3D.html", "build": ["{python}", "-c", "open(\\"ran.txt\\", \\"w\\").write(\\"x\\")"]}',
            )
            env = self._make_web_env(base)
            proc = _run([sys.executable, str(INSTALL_TOOL), "--dry-run"], cwd=project, env=env)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("dry-run", proc.stdout)
            self.assertIn("Metro3D.html", proc.stdout)
            self.assertIn(str(project / "Metro3D.html"), proc.stdout)
            self.assertFalse((project / "ran.txt").exists())
            self.assertFalse((base / "open.log").exists())

    @unittest.skipIf(os.name == "nt", "使用 POSIX shell 脚本伪造 open / xdg-open")
    def test_web_full_flow_builds_then_opens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            project = base / "WebProjects" / "Metro3D"
            _touch(
                project / "build.py",
                "from pathlib import Path\n"
                "Path('build.log').write_text('built', encoding='utf-8')\n"
                "Path('Metro3D.html').write_text('<!DOCTYPE html><html><body>ok</body></html>', encoding='utf-8')\n"
                "print('[ok] Metro3D.html')\n",
            )
            _touch(
                project / "web.json",
                '{"name": "Metro3D", "entry": "Metro3D.html", "build": ["{python}", "build.py"]}',
            )
            env = self._make_web_env(base)
            proc = _run([sys.executable, str(INSTALL_TOOL)], cwd=project, env=env)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("[ok] Metro3D.html", proc.stdout)
            self.assertIn("已用系统默认浏览器打开", proc.stdout)
            self.assertTrue((project / "Metro3D.html").is_file())
            self.assertTrue((project / "build.log").is_file())
            opened = (base / "open.log").read_text(encoding="utf-8")
            self.assertIn(str((project / "Metro3D.html").resolve()), opened)

            # --no-open：只构建，不再打开
            proc = _run([sys.executable, str(INSTALL_TOOL), "--no-open"], cwd=project, env=env)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("--no-open", proc.stdout)
            self.assertEqual(len((base / "open.log").read_text(encoding="utf-8").splitlines()), 1)

    def test_web_build_failure_aborts_before_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            project = base / "WebProjects" / "Broken"
            _touch(project / "Broken.html", "<!DOCTYPE html><html></html>")
            _touch(project / "build.py", "import sys\nprint('build boom')\nsys.exit(4)\n")
            _touch(project / "web.json", '{"name": "Broken", "entry": "Broken.html", "build": ["{python}", "build.py"]}')
            env = self._make_web_env(base)
            proc = _run([sys.executable, str(INSTALL_TOOL)], cwd=project, env=env)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("构建失败", proc.stderr)
            self.assertIn("退出码 4", proc.stderr)
            self.assertFalse((base / "open.log").exists())

    def test_web_missing_entry_and_invalid_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            project = base / "WebProjects" / "Ghost"
            _touch(project / "web.json", '{"name": "Ghost", "entry": "Ghost.html"}')
            env = self._make_web_env(base)
            proc = _run([sys.executable, str(INSTALL_TOOL)], cwd=project, env=env)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("找不到入口文件", proc.stderr)
            self.assertFalse((base / "open.log").exists())

            bad = base / "WebProjects" / "BadManifest"
            _touch(bad / "BadManifest.html", "<!DOCTYPE html><html></html>")
            _touch(bad / "web.json", "{not json")
            proc = _run([sys.executable, str(INSTALL_TOOL), "--dry-run"], cwd=bad, env=env)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("不是合法 JSON", proc.stderr)

            escape = base / "WebProjects" / "Escape"
            _touch(escape / "web.json", '{"entry": "../outside.html"}')
            proc = _run([sys.executable, str(INSTALL_TOOL)], cwd=escape, env=env)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("必须位于项目目录内", proc.stderr)

    def test_web_rejects_android_only_args(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "Metro3D"
            _touch(project / "Metro3D.html", "<!DOCTYPE html><html></html>")
            proc = _run([sys.executable, str(INSTALL_TOOL), "lite"], cwd=project)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("flavor", proc.stderr)
            proc = _run([sys.executable, str(INSTALL_TOOL), "release"], cwd=project)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("release", proc.stderr)

    def test_single_file_without_web_json_is_installable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            project = base / "WebProjects" / "Solo"
            _touch(project / "Solo.html", "<!DOCTYPE html><html><body>solo</body></html>")
            self.assertEqual(install_tool.detect_kind(project), "web")
            proc = _run([sys.executable, str(INSTALL_TOOL), "--dry-run"], cwd=project)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("入口：Solo.html", proc.stdout)
            self.assertIn("Solo.html", proc.stdout)


@unittest.skipIf(os.name == "nt", "假工具链使用 POSIX shell 脚本")
class FakeToolchainTests(unittest.TestCase):
    def _write_executable(self, path: Path, content: str) -> Path:
        _touch(path, content)
        path.chmod(0o755)
        return path

    def _setup_fake_env(self, base: Path) -> Dict[str, Path]:
        java_home = base / "jdk"
        self._write_executable(java_home / "bin" / "java", "#!/bin/sh\nexit 0\n")
        sdk = base / "sdk"
        adb = self._write_executable(
            sdk / "platform-tools" / "adb",
            "#!/bin/sh\n"
            'echo "$@" >> "$FAKE_ADB_LOG"\n'
            'if [ "$1" = "devices" ]; then\n'
            '  if [ "${FAKE_ADB_MULTI:-0}" = "1" ]; then\n'
            '    printf "List of devices attached\\nSERIAL1\\tdevice\\nSERIAL2\\tdevice\\n"\n'
            '  else\n'
            '    printf "List of devices attached\\nSERIAL1\\tdevice\\n"\n'
            '  fi\n'
            "  exit 0\n"
            "fi\n"
            'if [ "$2" = "get-state" ]; then echo device; exit 0; fi\n'
            "exit 0\n",
        )
        return {"java_home": java_home, "sdk": sdk, "adb": adb}

    def _make_project(self, root: Path) -> Path:
        project = root / "FakeApp"
        _touch(
            project / "gradlew",
            "#!/bin/sh\n"
            'echo "$@" >> "$FAKE_GRADLE_LOG"\n'
            "task=\"$1\"\n"
            'if [ "$task" = "clean" ]; then exit 0; fi\n'
            'case "$task" in\n'
            "  *LiteDebug) dir=lite/debug; name=app-lite-debug.apk ;;\n"
            "  *LiteRelease) dir=lite/release; name=app-lite-release.apk ;;\n"
            "  *) dir=debug; name=app-debug.apk ;;\n"
            "esac\n"
            'mkdir -p "app/build/outputs/apk/$dir"\n'
            'echo apk > "app/build/outputs/apk/$dir/$name"\n'
            "exit 0\n",
        )
        (project / "gradlew").chmod(0o755)
        _touch(project / "app" / "build.gradle.kts", 'defaultConfig { applicationId = "org.example.fakeapp" }\n')
        hook = _touch(project / "hooks" / "pre-build.sh", '#!/bin/sh\necho "hook:$1" >> "$FAKE_HOOK_LOG"\n')
        hook.chmod(0o755)
        return project

    def test_android_full_flow_release_with_flavor_clean(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tools = self._setup_fake_env(base)
            project = self._make_project(base)
            logs = {
                "FAKE_GRADLE_LOG": base / "gradle.log",
                "FAKE_ADB_LOG": base / "adb.log",
                "FAKE_HOOK_LOG": base / "hook.log",
            }
            env = _base_env(
                {
                    "JAVA_HOME": str(tools["java_home"]),
                    "ANDROID_HOME": str(tools["sdk"]),
                    **{k: str(v) for k, v in logs.items()},
                }
            )
            proc = _run(
                [sys.executable, str(INSTALL_TOOL), "lite", "release", "clean", "--device", "SERIAL1"],
                cwd=project,
                env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            gradle_log = logs["FAKE_GRADLE_LOG"].read_text(encoding="utf-8").splitlines()
            self.assertEqual(gradle_log[0], "clean")
            self.assertIn("assembleLiteRelease", gradle_log[1])
            self.assertEqual(logs["FAKE_HOOK_LOG"].read_text(encoding="utf-8").strip(), "hook:release")
            adb_log = logs["FAKE_ADB_LOG"].read_text(encoding="utf-8")
            self.assertIn("-s SERIAL1 install -r", adb_log)
            self.assertIn("app-lite-release.apk", adb_log)
            self.assertIn("shell monkey -p org.example.fakeapp", adb_log)
            self.assertIn("已启动：org.example.fakeapp", proc.stdout)
            self.assertIn("===== 完成 =====", proc.stdout)

    def test_android_multiple_devices_requires_device_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tools = self._setup_fake_env(base)
            project = self._make_project(base)
            env = _base_env(
                {
                    "JAVA_HOME": str(tools["java_home"]),
                    "ANDROID_HOME": str(tools["sdk"]),
                    "ADB_SERIAL": "",
                    "FAKE_ADB_MULTI": "1",
                    "FAKE_ADB_LOG": str(base / "adb.log"),
                    "FAKE_GRADLE_LOG": str(base / "gradle.log"),
                    "FAKE_HOOK_LOG": str(base / "hook.log"),
                }
            )
            proc = _run([sys.executable, str(INSTALL_TOOL)], cwd=project, env=env)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("--device", proc.stderr)
            self.assertIn("SERIAL1", proc.stderr)
            self.assertIn("SERIAL2", proc.stderr)
            self.assertFalse((base / "gradle.log").exists())

    def test_mac_full_flow_with_fake_installer_and_open(self) -> None:
        if sys.platform != "darwin":
            self.skipTest("macOS 分支只在 macOS 上运行")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "workspace"
            project = root / "eye-mouse"
            _touch(project / "app.json", '{"appName": "EyeMouse"}')
            installer = root / "AppInstaller.app" / "Contents" / "MacOS" / "AppInstaller"
            self._write_executable(
                installer,
                "#!/bin/sh\n"
                'echo "$@" >> "$FAKE_INSTALLER_LOG"\n'
                'mkdir -p "$(dirname "$0")/../../../apps/EyeMouse.app"\n'
                "exit 0\n",
            )
            fakebin = base / "bin"
            self._write_executable(fakebin / "open", '#!/bin/sh\necho "$@" >> "$FAKE_OPEN_LOG"\n')
            env = _base_env(
                {
                    "PATH": str(fakebin) + os.pathsep + os.environ.get("PATH", ""),
                    "FAKE_INSTALLER_LOG": str(base / "installer.log"),
                    "FAKE_OPEN_LOG": str(base / "open.log"),
                }
            )
            proc = _run([sys.executable, str(INSTALL_TOOL)], cwd=project, env=env)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            args = (base / "installer.log").read_text(encoding="utf-8")
            self.assertIn("--build", args)
            self.assertIn(str(project.resolve()), args)
            self.assertIn("EyeMouse.app", (base / "open.log").read_text(encoding="utf-8"))

            # --no-open 不打开
            proc = _run([sys.executable, str(INSTALL_TOOL), "--no-open"], cwd=project, env=env)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            open_lines = (base / "open.log").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(open_lines), 1)


if __name__ == "__main__":
    unittest.main()
