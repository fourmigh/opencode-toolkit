#!/usr/bin/env python3
"""opencode-toolkit 自测：session_cleanup.py 的倒计时/新消息取消/超时保留逻辑。

运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import unittest
from pathlib import Path
from typing import List
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SESSION_CLEANUP = REPO_ROOT / "tools" / "session_cleanup.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("opencode_session_cleanup", SESSION_CLEANUP)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cleanup = _load_module()


def _state(idle: int, busy: int) -> dict:
    return {"time": {"idle": idle, "busy": busy}}


def _msg(msg_id: str) -> dict:
    return {"id": msg_id, "type": "assistant", "time": {"created": 1}}


class SessionCleanupTests(unittest.TestCase):
    def test_is_idle(self) -> None:
        self.assertTrue(cleanup.is_idle(_state(300, 200)))
        self.assertTrue(cleanup.is_idle(_state(300, 0)))
        self.assertFalse(cleanup.is_idle(_state(100, 300)))
        self.assertFalse(cleanup.is_idle(_state(0, 0)))

    def test_message_fingerprint(self) -> None:
        a = [_msg("m1"), _msg("m2")]
        b = [_msg("m1"), _msg("m2")]
        c = [_msg("m1"), _msg("m2"), _msg("m3")]
        self.assertEqual(cleanup.message_fingerprint(a), cleanup.message_fingerprint(b))
        self.assertNotEqual(cleanup.message_fingerprint(a), cleanup.message_fingerprint(c))

    def test_worker_waits_for_idle_then_deletes(self) -> None:
        states = [_state(100, 300), _state(100, 300), _state(500, 300)]
        calls = {"session": 0}

        def fake_session(_opencode: str, _sid: str):
            index = min(calls["session"], len(states) - 1)
            calls["session"] += 1
            return states[index]

        with mock.patch.object(cleanup, "fetch_session", side_effect=fake_session), \
                mock.patch.object(cleanup, "fetch_messages", return_value=[_msg("m1")]), \
                mock.patch.object(cleanup, "delete_session") as delete_session:
            code = cleanup.run_worker("opencode", "ses_test", delay=0.05, poll_interval=0.01, idle_timeout=1.0)
        self.assertEqual(code, 0)
        self.assertGreaterEqual(calls["session"], 3)
        delete_session.assert_called_once_with("opencode", "ses_test")

    def test_new_message_during_countdown_keeps_session(self) -> None:
        messages: List[List[dict]] = [[_msg("m1")], [_msg("m1"), _msg("m2")], [_msg("m1"), _msg("m2")]]

        def fake_messages(_opencode: str, _sid: str):
            if len(messages) > 1:
                return messages.pop(0)
            return messages[0]

        with mock.patch.object(cleanup, "fetch_session", return_value=_state(300, 200)), \
                mock.patch.object(cleanup, "fetch_messages", side_effect=fake_messages), \
                mock.patch.object(cleanup, "delete_session") as delete_session:
            code = cleanup.run_worker("opencode", "ses_test", delay=0.05, poll_interval=0.01, idle_timeout=1.0)
        self.assertEqual(code, 0)
        delete_session.assert_not_called()

    def test_busy_during_countdown_keeps_session(self) -> None:
        states = [_state(300, 200), _state(300, 500), _state(300, 500)]

        def fake_session(_opencode: str, _sid: str):
            if len(states) > 1:
                return states.pop(0)
            return states[0]

        with mock.patch.object(cleanup, "fetch_session", side_effect=fake_session), \
                mock.patch.object(cleanup, "fetch_messages", return_value=[_msg("m1")]), \
                mock.patch.object(cleanup, "delete_session") as delete_session:
            code = cleanup.run_worker("opencode", "ses_test", delay=0.05, poll_interval=0.01, idle_timeout=1.0)
        self.assertEqual(code, 0)
        delete_session.assert_not_called()

    def test_idle_timeout_keeps_session(self) -> None:
        with mock.patch.object(cleanup, "fetch_session", return_value=_state(100, 300)), \
                mock.patch.object(cleanup, "delete_session") as delete_session:
            with self.assertRaises(cleanup.CleanupError):
                cleanup.run_worker("opencode", "ses_test", delay=0.05, poll_interval=0.01, idle_timeout=0.05)
        delete_session.assert_not_called()

    def test_schedule_worker_spawns_detached_process(self) -> None:
        with mock.patch.object(cleanup.subprocess, "Popen") as popen:
            cleanup.schedule_worker("opencode", "ses_test", 20)
        popen.assert_called_once()
        cmd = popen.call_args[0][0]
        kwargs = popen.call_args[1]
        self.assertIn("--worker", cmd)
        self.assertIn("--session", cmd)
        self.assertIn("ses_test", cmd)
        self.assertEqual(kwargs["stdout"], subprocess.DEVNULL)
        self.assertEqual(kwargs["env"]["OPENCODE_BIN"], "opencode")
        if os.name == "nt":
            self.assertIn("creationflags", kwargs)
        else:
            self.assertTrue(kwargs["start_new_session"])

    def test_main_requires_session_id(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "OPENCODE_SESSION_ID"}
        with mock.patch.dict(os.environ, env, clear=True):
            code = cleanup.main([])
        self.assertEqual(code, 1)

    def test_delay_from_env(self) -> None:
        with mock.patch.dict(os.environ, {"SHIP_SESSION_KEEP_SECONDS": "35"}):
            self.assertEqual(cleanup.delay_from_env(), 35.0)
        with mock.patch.dict(os.environ, {"SHIP_SESSION_KEEP_SECONDS": "bad"}):
            self.assertEqual(cleanup.delay_from_env(), cleanup.DEFAULT_DELAY)


if __name__ == "__main__":
    unittest.main()
