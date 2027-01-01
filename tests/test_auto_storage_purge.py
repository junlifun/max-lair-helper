# -*- coding: utf-8 -*-
"""自动清理必须避开自动化运行中；空闲后才执行，且永远不为了清理停引擎。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as app_mod  # noqa: E402


class _SyncThread:
    def __init__(self, target, args=(), daemon=False, name=""):
        self.target = target
        self.args = args
        self.started = False

    def start(self):
        self.started = True
        self.target(*self.args)


class AutoStoragePurgeTests(unittest.TestCase):
    def _api(self, running: bool):
        api = app_mod.Api.__new__(app_mod.Api)
        api.engine = SimpleNamespace(
            running=running,
            stop=lambda: (_ for _ in ()).throw(AssertionError("自动清理不能停止引擎")),
        )
        api._purge_running = False
        api._shutting_down = False
        api.logs = []
        api.log = lambda level, message, **data: api.logs.append((level, message))
        return api

    def test_storage_purge_refuses_both_auto_and_manual_while_running(self) -> None:
        api = self._api(True)
        started = []
        with patch.object(app_mod, "_TEST_UI", False), \
                patch.object(app_mod, "_mock_hardware_mode", lambda: False), \
                patch.object(app_mod.threading, "Thread",
                             lambda *a, **k: started.append(True)):
            for auto in (False, True):
                with self.subTest(auto=auto):
                    r = api.storage_purge(auto=auto)
                    self.assertFalse(r["ok"])
                    self.assertIn("运行中", r["error"])
        self.assertEqual(started, [], "运行中不能启动清理线程")
        self.assertFalse(api._purge_running)

    def test_storage_purge_can_start_auto_when_idle(self) -> None:
        api = self._api(False)
        starts = []

        class Thread(_SyncThread):
            def start(self):
                starts.append(True)

        with patch.object(app_mod, "_TEST_UI", False), \
                patch.object(app_mod, "_mock_hardware_mode", lambda: False), \
                patch.object(app_mod.threading, "Thread", Thread):
            r = api.storage_purge(auto=True)
        self.assertTrue(r["ok"])
        self.assertTrue(r["started"])
        self.assertEqual(starts, [True])
        self.assertTrue(api._purge_running)

    def test_worker_skips_if_engine_started_between_schedule_and_run(self) -> None:
        api = self._api(True)
        called = []
        api._purge_dir_by_age = lambda *a, **k: called.append(True) or (0, 0)
        api._storage_purge_worker(auto=True)
        self.assertEqual(called, [], "引擎已经启动时连一个目录都不能碰")
        self.assertFalse(api._purge_running or False)
        self.assertTrue(any("跳过" in msg for _, msg in api.logs))

    def test_auto_purge_waits_until_idle_without_stopping_engine(self) -> None:
        api = self._api(True)
        api.calls = []
        api.storage_purge = lambda auto=False: (
            api.calls.append(auto) or {"ok": True, "started": True}
        )
        sleeps = []

        def fake_sleep(seconds):
            sleeps.append(seconds)
            if seconds == app_mod.STORAGE_IDLE_POLL:
                # 第一次空闲轮询前引擎仍在运行；第二轮看到用户已停止。
                api.engine.running = False

        with patch.object(app_mod, "_TEST_UI", False), \
                patch.object(app_mod, "_mock_hardware_mode", lambda: False), \
                patch.object(app_mod.time, "sleep", fake_sleep):
            app_mod._auto_storage_purge(api, delay=20.0)
        self.assertEqual(sleeps, [20.0, app_mod.STORAGE_IDLE_POLL])
        self.assertEqual(api.calls, [True])
        self.assertFalse(api.engine.running)


if __name__ == "__main__":
    unittest.main()
