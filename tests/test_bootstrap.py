#!/usr/bin/env python3
"""opencode-toolkit 自测：install.sh / install.ps1 一键引导脚本（本地临时 Git 仓库，不访问网络）。

运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALL_SH = REPO_ROOT / "install.sh"
INSTALL_PS1 = REPO_ROOT / "install.ps1"
INSTALL_BAT = REPO_ROOT / "install.bat"

FIXTURE_INSTALL_PY = '''import argparse
import pathlib

parser = argparse.ArgumentParser()
parser.add_argument("--config-dir", required=True)
args, rest = parser.parse_known_args()
cfg = pathlib.Path(args.config_dir)
marker = cfg / "installed.txt"
if "--uninstall" in rest:
    if marker.exists():
        marker.unlink()
    print("fixture-uninstall-ok")
else:
    cfg.mkdir(parents=True, exist_ok=True)
    marker.write_text("%(version)s " + " ".join(rest), encoding="utf-8")
    print("fixture-install-ok")
'''


def _env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = os.environ.copy()
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["PYTHONUTF8"] = "1"
    if extra:
        env.update(extra)
    return env


def _run(cmd: List[str], cwd: Path, env: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env or _env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


class BootstrapTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="bootstrap-test-")
        self.base = Path(self._tmp.name)
        self.source = self.base / "source"
        self.source.mkdir()
        self._write_fixture("v1")
        self._git(self.source, "init", "-b", "main")
        self._git(self.source, "config", "user.name", "Bootstrap Test")
        self._git(self.source, "config", "user.email", "bootstrap@example.com")
        self._git(self.source, "config", "commit.gpgsign", "false")
        self._git(self.source, "add", "-A")
        self._git(self.source, "commit", "-m", "init")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _git(self, cwd: Path, *args: str) -> None:
        proc = _run(["git", *args], cwd=cwd)
        if proc.returncode != 0:
            raise AssertionError(f"git {' '.join(args)} failed:\n{proc.stdout}\n{proc.stderr}")

    def _write_fixture(self, version: str) -> None:
        (self.source / "install.py").write_text(
            FIXTURE_INSTALL_PY % {"version": version}, encoding="utf-8"
        )

    def _bootstrap_env(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        values = {
            "OPENCODE_TOOLKIT_REPO": str(self.source),
            "OPENCODE_TOOLKIT_DIR": str(self.base / "toolkit"),
        }
        if extra:
            values.update(extra)
        return _env(values)

    def _assert_install_update_uninstall(self, run_install) -> None:
        cfg = self.base / "config"
        toolkit = self.base / "toolkit"

        proc = run_install(["--copy", "--config-dir", str(cfg)])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        marker = cfg / "installed.txt"
        self.assertEqual(marker.read_text(encoding="utf-8"), "v1 --copy")
        self.assertTrue((toolkit / ".git").is_dir())

        # 模拟上游更新：再次运行脚本应 git pull 并重新执行 install.py
        self._write_fixture("v2")
        self._git(self.source, "add", "-A")
        self._git(self.source, "commit", "-m", "update fixture")
        proc = run_install(["--copy", "--config-dir", str(cfg)])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(marker.read_text(encoding="utf-8"), "v2 --copy")

        proc = run_install(["--uninstall", "--config-dir", str(cfg)])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse(marker.exists())

    @unittest.skipIf(os.name == "nt", "install.sh 在 POSIX 环境测试")
    def test_install_sh_install_update_uninstall(self) -> None:
        def run_install(args: List[str]):
            return _run(["bash", str(INSTALL_SH), *args], cwd=self.base, env=self._bootstrap_env())

        self._assert_install_update_uninstall(run_install)

    @unittest.skipIf(os.name == "nt", "install.sh 在 POSIX 环境测试")
    def test_install_sh_rejects_existing_non_git_dir(self) -> None:
        toolkit = self.base / "toolkit"
        toolkit.mkdir()
        keep = toolkit / "keep.txt"
        keep.write_text("keep", encoding="utf-8")
        proc = _run(
            ["bash", str(INSTALL_SH), "--copy", "--config-dir", str(self.base / "config")],
            cwd=self.base,
            env=self._bootstrap_env(),
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("不是 Git 仓库", proc.stderr)
        self.assertEqual(keep.read_text(encoding="utf-8"), "keep")

    def _powershell_command(self) -> Optional[List[str]]:
        if os.name == "nt":
            exe = shutil.which("powershell") or shutil.which("pwsh")
        else:
            exe = shutil.which("pwsh")
        if not exe:
            return None
        return [exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(INSTALL_PS1)]

    def test_install_ps1_install_update_uninstall(self) -> None:
        prefix = self._powershell_command()
        if prefix is None:
            self.skipTest("当前环境没有 PowerShell")
        if os.name != "nt" and not os.environ.get("CI"):
            self.skipTest("非 Windows 环境默认不跑 PowerShell 脚本测试（可在 CI 或设置 CI 后运行）")

        def run_install(args: List[str]):
            return _run(prefix + args, cwd=self.base, env=self._bootstrap_env())

        self._assert_install_update_uninstall(run_install)

    @unittest.skipIf(os.name != "nt", "install.bat 只在 Windows 测试")
    def test_install_bat_wrapper(self) -> None:
        cfg = self.base / "config-bat"
        proc = _run(
            ["cmd", "/c", str(INSTALL_BAT), "--copy", "--config-dir", str(cfg)],
            cwd=self.base,
            env=self._bootstrap_env(),
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual((cfg / "installed.txt").read_text(encoding="utf-8"), "v1 --copy")


if __name__ == "__main__":
    unittest.main()
