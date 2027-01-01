# -*- coding: utf-8 -*-
"""采集看门狗只退避重连，不停止引擎，也不因每次重试刷日志。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as app_mod  # noqa: E402
from app import CAP_WATCH_BACKOFF  # noqa: E402


def _api(stale_getter) -> app_mod.Api:
    api = app_mod.Api.__new__(app_mod.Api)
    api.capture = SimpleNamespace(running=True, stale=stale_getter)
    api._cap_starting = False
    api.logs = []
    api.log = lambda level, message, **data: api.logs.append((level, message))
    api.restarts = []
    api.capture_restart = lambda quiet=False: api.restarts.append(quiet)
    api.engine = SimpleNamespace(
        running=True,
        stop=lambda: (_ for _ in ()).throw(AssertionError("看门狗绝不能停止引擎")),
    )
    return api


class CapWatchdogTests(unittest.TestCase):
    def test_backoff_retries_without_stopping_engine_or_spamming_logs(self) -> None:
        api = _api(lambda: 15.0)
        state: dict = {}
        now = 100.0
        delays = []
        for _ in range(len(CAP_WATCH_BACKOFF) + 1):
            api._cap_watch_tick(state, now)
            delays.append(float(state["next_at"]) - now)
            now = float(state["next_at"])
        self.assertEqual(delays, [5.0, 10.0, 20.0, 30.0, 60.0, 120.0, 240.0, 300.0, 300.0])
        self.assertEqual(api.restarts, [True] * 9)
        self.assertEqual(state["attempts"], 9)
        self.assertTrue(state["outage"])
        self.assertEqual(sum(1 for lvl, _ in api.logs if lvl == "warn"), 1,
                         "同一次无帧事故只提示一次")
        self.assertFalse(any("恢复" in msg for _, msg in api.logs))
        # 如果这里调用了 engine.stop，上面的 lambda 会抛 AssertionError。
        self.assertTrue(api.engine.running)

    def test_recovery_logs_once_and_resets_retry_state(self) -> None:
        stale = {"value": 15.0}
        api = _api(lambda: stale["value"])
        state: dict = {}
        api._cap_watch_tick(state, 100.0)
        api._cap_watch_tick(state, 105.0)
        self.assertEqual(len(api.restarts), 2)
        stale["value"] = 0.5
        api._cap_watch_tick(state, 110.0)
        api._cap_watch_tick(state, 115.0)
        self.assertFalse(state["outage"])
        self.assertEqual(state["attempts"], 0)
        info = [msg for lvl, msg in api.logs if lvl == "info"]
        self.assertEqual(len(info), 1)
        self.assertIn("已恢复新帧", info[0])
        self.assertIn("期间重连 2 次", info[0])
        self.assertEqual(sum(1 for lvl, _ in api.logs if lvl == "warn"), 1)
        self.assertEqual(len(api.restarts), 2, "恢复后不再重连")

    def test_quiet_restart_writes_no_internal_logs(self) -> None:
        api = app_mod.Api.__new__(app_mod.Api)
        api._cap_starting = False
        api.logs = []
        api.log = lambda level, message, **data: api.logs.append((level, message))
        api.capture = SimpleNamespace(
            running=False, error="", stop=lambda: None, start=lambda: True,
        )
        api._apply_capture = lambda: None
        api._capture_status = lambda: {"ok": True}
        # 用同步假线程执行后台 run()，确保内部日志分支也会走到。
        class SyncThread:
            def __init__(self, target, daemon, name):
                self.target = target

            def start(self):
                self.target()

        with patch.object(app_mod.threading, "Thread", SyncThread), \
                patch.object(app_mod.time, "sleep", lambda seconds: None):
            api.capture_restart(quiet=True)
        self.assertEqual(api.logs, [], "看门狗重试不能逐次写“正在重连/重连失败”")
        self.assertFalse(api._cap_starting)


if __name__ == "__main__":
    unittest.main()
