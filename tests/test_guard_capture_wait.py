# -*- coding: utf-8 -*-
"""采集等待不是卡死：Guard 的 8 分钟无动作保护必须跳过等待期。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import guard as guard_mod  # noqa: E402
from core.guard import LoadGuard  # noqa: E402


class GuardCaptureWaitTests(unittest.TestCase):
    def _guard(self, *, waiting: bool):
        stops = []
        logs = []
        engine = SimpleNamespace(
            running=True,
            step_index=7,
            state="等待采集恢复" if waiting else "阶段1·战斗",
            _last_activity=0.0,
            _capture_waiting=waiting,
            last_error="",
            _guard_stop=False,
            stop=lambda user=True: stops.append(user),
        )
        guard = LoadGuard(engine, lambda level, msg: logs.append((level, msg)),
                          lambda: {"flow": {"guard_level": "normal"}})
        guard._last_step = 7
        guard._last_state = engine.state
        guard._last_step_at = 100.0
        return guard, stops, logs

    def test_stuck_guard_is_skipped_while_waiting_for_capture(self) -> None:
        guard, stops, logs = self._guard(waiting=True)
        with patch.object(guard, "_tree_cpu", return_value=1.0), \
                patch.object(guard, "_avail_mb", return_value=99999.0), \
                patch.object(guard_mod.time, "time", return_value=1000.0):
            guard._tick()
        self.assertEqual(stops, [], "采集等待期间不能按卡死停掉引擎")
        self.assertEqual(logs, [])
        self.assertEqual(guard._last_step_at, 1000.0, "等待期间应持续推进卡死计时基准")

    def test_stuck_guard_still_stops_after_capture_recovers(self) -> None:
        guard, stops, logs = self._guard(waiting=False)
        with patch.object(guard, "_tree_cpu", return_value=1.0), \
                patch.object(guard, "_avail_mb", return_value=99999.0), \
                patch.object(guard_mod.time, "time", return_value=1000.0):
            guard._tick()
        self.assertEqual(stops, [False], "恢复采集后仍应按普通卡死保护安全停止")
        self.assertTrue(any(level == "error" and "没有任何动作" in msg for level, msg in logs))


if __name__ == "__main__":
    unittest.main()
