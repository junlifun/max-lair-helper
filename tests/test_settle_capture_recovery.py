"""v0.4.14-v5：结算等待采集恢复，不把无新帧当成未闪，也不放宽闪光安全锁。"""
from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import engine as engine_mod  # noqa: E402
from core.engine import Engine, StopRequested  # noqa: E402


class _Clock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


class _ReachedSettlement(Exception):
    pass


def _settle_engine(clock: _Clock, *, ready_at: float, recognizes: bool = False) -> Engine:
    e = Engine.__new__(Engine)
    e._safety_stop = False
    e._boss_shiny_hit = False
    e._shiny_check_clear = False
    e._allow_capture_wait = False
    e._trip_catches = []
    e.step = 0
    e.phase = ""
    e.state = ""
    e.last_error = ""
    e._dlg_last_t = -9999.0
    e.logs = []
    e.notifications = []
    e.on_log = lambda level, message, **data: e.logs.append((level, message))
    e._notify = lambda *args: e.notifications.append(args)
    # 真实 _check 的 _track_step 等与本次判定无关；采集超时放行单独测试。
    e._check = lambda: None
    e._frame = lambda: None if clock.now < ready_at else object()

    def hit(keys):
        if recognizes:
            raise _ReachedSettlement()
        return "", 0.0

    e._hit = hit
    e._ocr_here = lambda *a, **kw: False
    e._leave_ask_here = lambda: False
    e._settle_menu_open = lambda: False
    e._dialog_text = lambda: ""
    e._await = lambda *a, **kw: False
    e.press = lambda *a, **kw: None
    e._sleep = lambda ms: setattr(clock, "now", clock.now + ms / 1000.0)
    return e


class SettleCaptureRecoveryTests(unittest.TestCase):
    def test_waits_more_than_40s_for_fresh_frame_then_recognizes(self) -> None:
        clock = _Clock()
        e = _settle_engine(clock, ready_at=clock.now + 60, recognizes=True)
        with patch.object(engine_mod.settings_mod, "load", return_value={"flow": {"shiny_check": True}}), \
                patch.object(engine_mod.time, "time", side_effect=clock):
            with self.assertRaises(_ReachedSettlement):
                Engine._stage_settle(e, {"settle": {"take": "shiny"}})
        self.assertGreaterEqual(clock.now - 1000.0, 60.0)
        self.assertFalse(e._allow_capture_wait)
        self.assertFalse(e._safety_stop)
        self.assertTrue(any(lvl == "warn" and "等待采集卡重连" in msg for lvl, msg in e.logs))
        self.assertTrue(any(lvl == "info" and "采集画面已恢复" in msg for lvl, msg in e.logs))

    def test_capture_never_recovers_keeps_safety_stop_without_guessing(self) -> None:
        clock = _Clock()
        e = _settle_engine(clock, ready_at=float("inf"))
        with patch.object(engine_mod.settings_mod, "load", return_value={"flow": {"shiny_check": True}}), \
                patch.object(engine_mod.time, "time", side_effect=clock):
            with self.assertRaises(StopRequested):
                Engine._stage_settle(e, {"settle": {"take": "shiny"}})
        self.assertTrue(e._safety_stop)
        self.assertFalse(e._allow_capture_wait)
        self.assertIn("没有恢复", e.last_error)
        self.assertEqual(e.notifications[0][0], "incomplete")

    def test_recovered_frames_confirm_boss_not_shiny_then_leave_and_continue(self) -> None:
        clock = _Clock()
        e = _settle_engine(clock, ready_at=clock.now + 60)
        recognized_at = []
        settled_at = []

        def hit(keys):
            recognized_at.append(clock.now)
            return "捉到", 99.0

        e._hit = hit
        e._trip_catches = [{"boss": True}]
        e._dry_run = False

        def settle_with_shiny(take):
            settled_at.append(clock.now)
            return "leave"

        e._settle_with_shiny = settle_with_shiny
        e._leave_settle = lambda boss_only=False: True
        e._timing_commit = lambda profile: None
        e._stage_restart = lambda timeout: True
        e.say = lambda text: None
        with patch.object(engine_mod.settings_mod, "load", return_value={"flow": {"shiny_check": True}}), \
                patch.object(engine_mod.time, "time", side_effect=clock):
            result = Engine._stage_settle(e, {"settle": {"take": "shiny"}})
        self.assertTrue(result)  # 回到主循环继续下一趟；未闪且离开成功后不会残留安全锁
        self.assertFalse(e._safety_stop)
        self.assertFalse(e._boss_shiny_hit)
        self.assertFalse(e._allow_capture_wait)
        self.assertEqual(e.state, "最终段·结算")
        self.assertGreater(clock.now - 1000.0, 60.0)
        # 识别到列表后固定等满 1 秒，才进入开菜单验闪（实际开菜单前还会等画面稳定）。
        self.assertGreaterEqual(settled_at[0] - recognized_at[0], 1.0)

    def test_fresh_frames_that_really_show_unknown_page_still_safety_stop(self) -> None:
        clock = _Clock()
        e = _settle_engine(clock, ready_at=-float("inf"), recognizes=False)
        with patch.object(engine_mod.settings_mod, "load", return_value={"flow": {"shiny_check": True}}), \
                patch.object(engine_mod.time, "time", side_effect=clock):
            with self.assertRaises(StopRequested):
                Engine._stage_settle(e, {"settle": {"take": "shiny"}})
        self.assertTrue(e._safety_stop)
        self.assertIn("没认出结算页", e.last_error)
        self.assertFalse(any("采集画面已恢复" in msg for _, msg in e.logs))

    def test_check_only_relaxes_stale_watchdog_while_waiting_capture(self) -> None:
        e = Engine.__new__(Engine)
        e._alive = threading.Event()
        e._alive.set()
        e._paused = threading.Event()
        e._track_step = lambda: None
        e.capture = SimpleNamespace(stale=lambda: 55.0)
        e.last_error = ""
        e.on_log = lambda *a, **kw: None
        e._allow_capture_wait = True
        Engine._check(e)  # 等待采集恢复期间不触发“40 秒无新帧”通用停止
        e._allow_capture_wait = False
        with self.assertRaises(StopRequested):
            Engine._check(e)
        self.assertIn("40 秒没有新帧", e.last_error)


if __name__ == "__main__":
    unittest.main()
