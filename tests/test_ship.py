#!/usr/bin/env python3
"""opencode-toolkit 自测：在临时目录里创建真实 git 仓库与 bare 远端验证 ship.py / install.py。

运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
SHIP = REPO_ROOT / "tools" / "ship.py"
INSTALL = REPO_ROOT / "install.py"


def _env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = os.environ.copy()
    # 隔离宿主机的 git 全局配置（签名、换行符、hooks 等），保证测试可重复
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["PYTHONUTF8"] = "1"
    if extra:
        env.update(extra)
    return env


def run(cmd: List[str], cwd: Path, env: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env or _env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


class ShipTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="ship-test-")
        self.base = Path(self._tmp.name)
        self.repo = self.base / "repo"
        self.remote = self.base / "remote.git"
        self.repo.mkdir()
        self._git(self.repo, "init", "-b", "main")
        self._git(self.repo, "config", "user.name", "Ship Test")
        self._git(self.repo, "config", "user.email", "ship@example.com")
        self._git(self.repo, "config", "commit.gpgsign", "false")
        subprocess.run(
            ["git", "init", "--bare", "-b", "main", str(self.remote)],
            env=_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
        )
        self._git(self.repo, "remote", "add", "origin", str(self.remote))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # -- helpers ---------------------------------------------------------

    def _git(self, cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        proc = run(["git", *args], cwd=cwd)
        if check and proc.returncode != 0:
            raise AssertionError(f"git {' '.join(args)} failed:\n{proc.stdout}\n{proc.stderr}")
        return proc

    def _ship(self, *args: str, extra_env: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
        return run([sys.executable, str(SHIP), *args], cwd=self.repo, env=_env(extra_env))

    def _write(self, rel: str, content: str) -> Path:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def _commit_count(self) -> int:
        return int(self._git(self.repo, "rev-list", "--count", "HEAD", check=False).stdout.strip() or "0")

    def _remote_head(self, branch: str = "main") -> str:
        out = self._git(self.base, "ls-remote", "--heads", str(self.remote), f"refs/heads/{branch}").stdout.strip()
        return out.split()[0] if out else ""

    def _init_first_commit(self, name: str = "提交并推送") -> None:
        self._write("README.md", "# demo\n")
        proc = self._ship("-m", name)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def _make_other_clone(self) -> Path:
        other = self.base / "other"
        self._git(self.base, "clone", str(self.remote), str(other))
        self._git(other, "config", "user.name", "Other")
        self._git(other, "config", "user.email", "other@example.com")
        self._git(other, "config", "commit.gpgsign", "false")
        return other

    # -- tests -----------------------------------------------------------

    def test_first_commit_sets_upstream_and_pushes(self) -> None:
        self._init_first_commit("首次提交：新增 README")
        self.assertEqual(self._git(self.repo, "log", "-1", "--format=%s").stdout.strip(), "首次提交：新增 README")
        self.assertTrue(self._remote_head("main"))
        self.assertEqual(self._remote_head("main"), self._git(self.repo, "rev-parse", "HEAD").stdout.strip())
        upstream = self._git(self.repo, "rev-parse", "--abbrev-ref", "@{u}").stdout.strip()
        self.assertEqual(upstream, "origin/main")
        self.assertEqual(self._git(self.repo, "status", "--porcelain").stdout.strip(), "")

    def test_no_changes_fails(self) -> None:
        self._init_first_commit()
        proc = self._ship("-m", "empty")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("没有可提交的改动", proc.stderr)
        self.assertEqual(self._commit_count(), 1)

    def test_hook_failure_aborts_without_staging(self) -> None:
        self._init_first_commit()
        self._write(".ship/check.py", "import sys\nprint('check boom')\nsys.exit(3)\n")
        self._write("a.txt", "changed\n")
        proc = self._ship("-m", "should not commit")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("check boom", proc.stdout + proc.stderr)
        self.assertIn("仓库检查未通过", proc.stderr)
        self.assertEqual(self._commit_count(), 1)
        self.assertEqual(self._git(self.repo, "diff", "--cached", "--name-only").stdout.strip(), "")
        self.assertEqual(self._remote_head("main"), self._git(self.repo, "rev-parse", "HEAD~0").stdout.strip())  # 仅第一次提交在远端
        # 工作区改动仍在，未被回滚
        self.assertEqual((self.repo / "a.txt").read_text(encoding="utf-8"), "changed\n")

    def test_hook_receives_files_and_dry_run_flag(self) -> None:
        marker = self.base / "marker.json"
        self._write(
            ".ship/check.py",
            "import json, os\n"
            "from pathlib import Path\n"
            "files = json.loads(Path(os.environ['SHIP_FILES_FILE']).read_text(encoding='utf-8'))\n"
            "Path(os.environ['SHIP_TEST_MARKER']).write_text(\n"
            "    json.dumps({'files': files, 'dry': os.environ.get('SHIP_DRY_RUN')}), encoding='utf-8')\n",
        )
        self._write("a.txt", "hello\n")
        extra = {"SHIP_TEST_MARKER": str(marker)}

        proc = self._ship("--dry-run", "-m", "试运行", extra_env=extra)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("dry-run", proc.stdout)
        self.assertEqual(self._commit_count(), 0)
        data = json.loads(marker.read_text(encoding="utf-8"))
        self.assertEqual(data["dry"], "1")
        self.assertIn("a.txt", data["files"])

        proc = self._ship("-m", "带上检查提交", extra_env=extra)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = json.loads(marker.read_text(encoding="utf-8"))
        self.assertEqual(data["dry"], "0")
        self.assertIn("a.txt", data["files"])
        self.assertIn(".ship/check.py", data["files"])
        self.assertEqual(self._commit_count(), 1)
        self.assertTrue(self._remote_head("main"))

    def test_sensitive_file_blocked(self) -> None:
        self._write("release.p12", "fake secret")
        proc = self._ship("-m", "add secret")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("不应提交", proc.stderr)
        self.assertIn("release.p12", proc.stderr)
        self.assertEqual(self._commit_count(), 0)
        self.assertTrue((self.repo / "release.p12").exists())

    def test_env_template_allowed_but_env_blocked(self) -> None:
        self._write(".env.example", "KEY=changeme\n")
        proc = self._ship("-m", "add env template")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self._write(".env", "KEY=real-secret\n")
        proc = self._ship("-m", "add real env")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(".env", proc.stderr)
        self.assertEqual(self._commit_count(), 1)

    def test_large_file_blocked(self) -> None:
        (self.repo / "big.bin").write_bytes(b"0" * (1024 * 1024 + 123))
        proc = self._ship("--max-file-mb", "1", "-m", "add big")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("文件过大", proc.stderr)
        self.assertEqual(self._commit_count(), 0)

    def test_dry_run_without_message(self) -> None:
        self._write("a.txt", "hello\n")
        proc = self._ship("--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("a.txt", proc.stdout)
        self.assertIn("未暂存、未提交、未推送", proc.stdout)
        self.assertEqual(self._commit_count(), 0)

    def test_missing_message_fails(self) -> None:
        self._write("a.txt", "hello\n")
        proc = self._ship()
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("缺少提交信息", proc.stderr)
        self.assertEqual(self._commit_count(), 0)

    def test_message_file(self) -> None:
        self._write("a.txt", "hello\n")
        msg_file = self.base / "commit-msg.txt"
        msg_file.write_text('完善 "引号" 与多行\n\n- 第一条\n- 第二条\n', encoding="utf-8")
        proc = self._ship("--message-file", str(msg_file))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        subject = self._git(self.repo, "log", "-1", "--format=%s").stdout.strip()
        body = self._git(self.repo, "log", "-1", "--format=%b").stdout
        self.assertEqual(subject, '完善 "引号" 与多行')
        self.assertIn("- 第一条", body)

    def test_detached_head_rejected(self) -> None:
        self._init_first_commit()
        self._git(self.repo, "checkout", "--detach", "HEAD")
        self._write("a.txt", "x\n")
        proc = self._ship("-m", "detached")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("detached HEAD", proc.stderr)
        self.assertEqual(self._commit_count(), 1)

    def test_branch_mismatch_rejected(self) -> None:
        self._init_first_commit()
        self._write("a.txt", "x\n")
        proc = self._ship("--branch", "develop", "-m", "wrong branch")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--branch develop", proc.stderr)
        self.assertEqual(self._commit_count(), 1)
        self.assertEqual(self._git(self.repo, "status", "--porcelain").stdout.strip(), "?? a.txt")

    def test_no_push_only_commits_locally(self) -> None:
        self._init_first_commit()
        remote_before = self._remote_head("main")
        self._write("a.txt", "local\n")
        proc = self._ship("--no-push", "-m", "仅本地提交")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self._commit_count(), 2)
        self.assertEqual(self._remote_head("main"), remote_before)

    def test_retry_push_pushes_existing_commit_without_committing(self) -> None:
        self._init_first_commit("初始")
        self._write("a.txt", "local\n")
        proc = self._ship("--no-push", "-m", "仅本地提交")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self._commit_count(), 2)
        self._write("pending.txt", "未提交改动\n")

        proc = self._ship("--retry-push")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("已推送到 origin/main", proc.stdout)
        self.assertEqual(self._commit_count(), 2)
        self.assertEqual(self._remote_head("main"), self._git(self.repo, "rev-parse", "HEAD").stdout.strip())
        status = self._git(self.repo, "status", "--porcelain").stdout
        self.assertIn("?? pending.txt", status)

    def test_retry_push_rejects_commit_options(self) -> None:
        self._init_first_commit()
        proc = self._ship("--retry-push", "-m", "x")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--retry-push", proc.stderr)

    def test_behind_remote_is_rebased_then_pushed(self) -> None:
        self._init_first_commit("初始")
        other = self._make_other_clone()
        (other / "from-other.txt").write_text("other\n", encoding="utf-8")
        self._git(other, "add", "-A")
        self._git(other, "commit", "-m", "另一台机器的提交")
        self._git(other, "push", "origin", "main")

        self._write("local.txt", "local\n")
        proc = self._ship("-m", "本地新提交")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

        subjects = self._git(self.repo, "log", "--format=%s", "-3").stdout.splitlines()
        self.assertEqual(subjects[0], "本地新提交")
        self.assertEqual(subjects[1], "另一台机器的提交")
        self.assertEqual(subjects[2], "初始")
        self.assertEqual(self._remote_head("main"), self._git(self.repo, "rev-parse", "HEAD").stdout.strip())
        self.assertFalse((self.repo / ".git" / "rebase-merge").exists())
        self.assertFalse((self.repo / ".git" / "rebase-apply").exists())

    def test_install_and_uninstall_copy_mode(self) -> None:
        cfg = self.base / "opencode-config"
        cfg.mkdir()
        (cfg / "service.json").write_text("{}", encoding="utf-8")
        proc = run([sys.executable, str(INSTALL), "--copy", "--config-dir", str(cfg)], cwd=REPO_ROOT)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        ship_md = cfg / "commands" / "ship.md"
        ship_py = cfg / "tools" / "ship.py"
        cleanup_py = cfg / "tools" / "session_cleanup.py"
        install_md = cfg / "commands" / "install.md"
        install_py = cfg / "tools" / "install.py"
        self.assertTrue(ship_md.is_file())
        self.assertTrue(ship_py.is_file())
        self.assertTrue(cleanup_py.is_file())
        self.assertTrue(install_md.is_file())
        self.assertTrue(install_py.is_file())
        text = ship_md.read_text(encoding="utf-8")
        self.assertNotIn("{{SHIP_CMD}}", text)
        self.assertNotIn("{{SESSION_CLEANUP_CMD}}", text)
        self.assertIn("ship.py", text)
        self.assertIn("session_cleanup.py", text)
        self.assertIn("$ARGUMENTS", text)
        self.assertIn("subagent: true", text)
        self.assertIn("agent: build", text)
        self.assertIn("工作区没有可提交的改动", text)
        self.assertIn("git rev-list --count @{u}..HEAD", text)
        self.assertIn("本地未推送提交", text)
        self.assertIn("--retry-push`，直接按第 6 步处理结果", text)
        self.assertIn("不需要显示倒计时", text)
        self.assertNotIn("20 秒后自动关闭", text)
        self.assertIn("失败/未推送时一律保留本次临时会话", text)
        self.assertIn("question", text)
        self.assertIn("确认提交信息", text)
        self.assertIn("使用推荐提交信息", text)
        self.assertNotIn("只用首行", text)
        self.assertNotIn("取消提交", text)
        self.assertIn("--retry-push", text)
        self.assertIn("等待 VPN 就绪", text)
        self.assertIn("已打开 VPN，重试推送", text)
        self.assertIn("结束，不再推送", text)
        self.assertEqual(ship_py.read_bytes(), SHIP.read_bytes())
        self.assertEqual(cleanup_py.read_bytes(), (REPO_ROOT / "tools" / "session_cleanup.py").read_bytes())
        install_text = install_md.read_text(encoding="utf-8")
        self.assertNotIn("{{INSTALL_CMD}}", install_text)
        self.assertIn("install.py", install_text)
        self.assertIn("$ARGUMENTS", install_text)
        self.assertIn("question", install_text)
        self.assertIn("multiple", install_text)
        self.assertIn("--choices", install_text)
        self.assertIn("等待设备连接", install_text)
        self.assertIn("已连接设备，重试安装", install_text)
        self.assertIn("结束，不再安装", install_text)
        self.assertEqual(install_py.read_bytes(), (REPO_ROOT / "tools" / "install.py").read_bytes())

        proc = run([sys.executable, str(INSTALL), "--uninstall", "--config-dir", str(cfg)], cwd=REPO_ROOT)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse(ship_md.exists())
        self.assertFalse(ship_py.exists())
        self.assertFalse(cleanup_py.exists())
        self.assertFalse(install_md.exists())
        self.assertFalse(install_py.exists())
        self.assertTrue((cfg / "service.json").exists())  # 不碰其它配置


if __name__ == "__main__":
    unittest.main()
