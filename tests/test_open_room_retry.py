# -*- coding: utf-8 -*-
"""开房失败自动重开：旧进程不能留给下一趟，最多重开一次，仍失败才安全停止。

真机日志（2026-12-30 19:11～19:16）：
- 第 24 趟的开房进程在 19:11:22 启动，主机广播后控制台一直未完成加入；
- 引擎 180 秒判失败并恢复，但 300 秒上限的旧进程仍在跑；
- 第 25 趟误复用旧进程，19:16:32 旧进程正常退出（码 0），引擎却报成开房板异常。

回归覆盖三个点：
1. 开房程序等待中退出应返回“本趟失败、可重开”，不能立即 StopRequested；
2. 引擎最多自动重开一次，仍失败就安全停止并保留真实原因；
3. 开房进程的“本趟归属”判断：首趟可用预开房，后续/上次运行的旧进程必须清掉重开。
"""
from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app as app_mod  # noqa: E402
import core.engine as engine_mod  # noqa: E402
from core.engine import (  # noqa: E402
    Engine, LAN_REENABLE_STOP_S, OPEN_ROOM_MAX_ATTEMPTS, StopRequested,
)


def _bare_engine() -> Engine:
    e = Engine.__new__(Engine)
    e._paused = threading.Event()
    e._pause_started = 0.0
    e._paused_total = 0.0
    e.step = 0
    e.phase = ""
    e.step_started = 0.0
    e._step_started_active = 0.0
    e._stage_name = lambda *a, **k: "阶段1"
    e.logs = []
    e.log = lambda level, msg, **kw: e.logs.append((level, msg))
    e.say = lambda *a, **k: None
    return e


class OpenRoomRetryTests(unittest.TestCase):
    def test_exit_while_waiting_returns_retryable_failure_not_stop(self) -> None:
        """等待中旧开房进程退出：本趟返回失败交给上层重开，不立即停机。"""
        e = _bare_engine()
        e._ensure_host = lambda: None
        e._check = lambda: None
        e._match_screen_state = lambda *a, **k: "waiting"
        e.host_status = lambda: {"running": False, "error": "", "exit_code": 0}
        e.last_error = ""
        clock = [1000.0]

        def fake_sleep(ms):
            clock[0] += max(float(ms) / 1000.0, 1.0)

        def forbidden_press(*a, **k):
            raise AssertionError("开房失败时一个按键都不能补发")

        e._sleep = fake_sleep
        e.press = forbidden_press
        with patch.object(engine_mod.time, "time", side_effect=lambda: clock[0]):
            self.assertFalse(e._stage_open_room())
        self.assertIn("开房失败", e.last_error)
        self.assertIn("重新开房", e.last_error)
        self.assertIn("返回码 0", e.last_error)
        self.assertIn("等待控制台加入超时", e.last_error)
        self.assertNotIn("开房板状态异常", e.last_error)
        self.assertTrue(any(level == "warn" for level, _ in e.logs))

    def test_waiting_timeout_is_reported_as_console_join_timeout(self) -> None:
        """屏幕确实在‘正在等待连接’时，超时不能说成没认出匹配界面。"""
        e = _bare_engine()
        e._ensure_host = lambda: None
        e._check = lambda: None
        e._match_screen_state = lambda *a, **k: "waiting"
        e.host_status = None       # 不触发进程退出分支，只验证 180 秒超时原因
        e.last_error = ""
        clock = [1000.0]

        def fake_sleep(ms):
            clock[0] += 20.0

        def forbidden_press(*a, **k):
            raise AssertionError("等待连接期间绝不按键")

        e._sleep = fake_sleep
        e.press = forbidden_press
        with patch.object(engine_mod.time, "time", side_effect=lambda: clock[0]):
            self.assertFalse(e._stage_open_room())
        self.assertIn("等待控制台加入房间超过 180 秒", e.last_error)
        self.assertIn("重新开房", e.last_error)
        self.assertNotIn("180 秒内没认出任何", e.last_error)

    def test_engine_reopens_once_then_stops_safely_on_second_room_failure(self) -> None:
        """第 1 次开房失败自动恢复并重开；第 2 次仍失败就停机，不再空转。"""
        e = _bare_engine()
        e.profile = {"name": "单元测试", "retry": {"on_fail": True, "max": 0}}
        e._alive = threading.Event()
        e._alive.set()
        e._dlg_stop = threading.Event()
        e._finish_requested = False
        e._user_stop_requested = False
        e._dry_run = False
        e._boss_shiny_hit = False
        e._safety_stop = False
        e._guard_stop = False
        e._take_fail = False
        e._settle_cursor_retry = False
        e._auto_recover = True
        e._room_failed = False
        e._room_fail_streak = 0
        e._door_missed = False
        e._early_settle = False
        e._trip_catches = []
        e.trips = 0
        e.session_trips = 0
        e.wins = 0
        e.fails = 0
        e.session_wins = 0
        e.session_fails = 0
        e.recoveries = 0
        e.session_recoveries = 0
        e.last_result = ""
        e.last_error = ""
        e.on_stat = None
        calls = []
        recoveries = []
        notices = []

        def one_adventure(profile):
            calls.append(profile)
            e._room_failed = True
            e.last_error = "开房失败：测试用旧进程退出"
            return False

        e._one_adventure = one_adventure
        e._timing_fail = lambda: None
        e._sleep = lambda ms: None
        e._stage_restart = lambda timeout: recoveries.append(timeout) or True
        e._notify = lambda kind, *a, **k: notices.append(kind)
        e._run()

        self.assertEqual(len(calls), OPEN_ROOM_MAX_ATTEMPTS,
                         "开房最多尝试两次：首次 + 自动重开一次")
        self.assertEqual(len(recoveries), 1, "只在第一次失败后恢复并重开，第二次直接停")
        self.assertIn("连续 2 次开房失败", e.last_error)
        self.assertNotIn("开房板状态异常", e.last_error)
        self.assertEqual(e.state, "空闲")
        self.assertIn("stopped_unrecovered", notices,
                      "两次开房失败后走异常停机通知，不伪装成用户主动停止")
        # 不能再触发旧版 StopRequested 的自动重启游戏分支。
        self.assertEqual(e.recoveries, 0)

    def test_lan_after_game_restart_stops_early_with_reenable_instruction(self) -> None:
        """游戏恢复重启过、本地 LAN 一直等不到广播：25 秒后停，不再空等 180 秒。"""
        e = _bare_engine()
        e._ensure_host = lambda: None
        e._check = lambda: None
        e._match_screen_state = lambda *a, **k: "waiting"
        e._game_restarted = True
        e.last_error = ""
        e.host_status = lambda: {
            "running": True, "process_use_lan": True,
            "lan_broadcast_seen": False,
        }
        clock = [1000.0]
        e._now = lambda: clock[0]

        def fake_sleep(ms):
            clock[0] += 5.0

        def forbidden_press(*a, **k):
            raise AssertionError("等 Switch 广播时绝不按键")

        e._sleep = fake_sleep
        e.press = forbidden_press
        with self.assertRaises(StopRequested):
            e._stage_open_room()
        self.assertLess(clock[0] - 1000.0, 60.0,
                        "必须在 25 秒确认后停下，不能空等两次 180 秒")
        self.assertIn("本地模式会被重置", e.last_error)
        self.assertIn(f"{LAN_REENABLE_STOP_S:.0f} 秒", e.last_error)
        self.assertIn("L + R + 按下左摇杆", e.last_error)
        self.assertIn("游戏内「设置」", e.last_error)
        self.assertIn("再回「极巨大冒险」联机界面点开始", e.last_error)
        self.assertFalse(Engine._recover_allowed(e.last_error),
                         "这是需要用户重开本地模式，不能再次自动重启游戏")

    def test_lan_early_stop_does_not_trigger_when_broadcast_was_seen(self) -> None:
        """广播已收到、只是转场慢时，保留原来的 180 秒等待，不误停。"""
        e = _bare_engine()
        e._ensure_host = lambda: None
        e._check = lambda: None
        e._match_screen_state = lambda *a, **k: "waiting"
        e._game_restarted = True
        e.last_error = ""
        e.host_status = lambda: {
            "running": True, "process_use_lan": True,
            "lan_broadcast_seen": True,
        }
        clock = [1000.0]
        e._now = lambda: clock[0]
        e._sleep = lambda ms: clock.__setitem__(0, clock[0] + 20.0)
        e.press = lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("等房间期间绝不按键"))
        self.assertFalse(e._stage_open_room())
        self.assertIn("等待控制台加入房间超过 180 秒", e.last_error)
        self.assertNotIn("本地模式会被重置", e.last_error)

    def test_successful_game_recovery_marks_restart_for_lan_guard(self) -> None:
        """恢复流程真的重启过游戏才打开早停判断，没重启过不能误伤。"""
        e = Engine.__new__(Engine)
        e._safety_stop = False
        e._boss_shiny_hit = False
        e._auto_recover = True
        e._current_stage_name = lambda: "阶段1"
        e.state = ""
        e.last_error = ""
        e.log = lambda *a, **k: None
        e.press = lambda *a, **k: None
        e._check = lambda: None
        e._sleep = lambda ms: None
        e._now = lambda: 100.0
        e._ocr_here = lambda key, *a, **k: key in (
            "home_hint", "home_close_tip", "save_ask")
        e._lan_initial_visible = lambda: False
        self.assertTrue(e._recover_game(enable_lan=False))
        self.assertTrue(e._game_restarted,
                        "恢复成功回到洞口后必须打上‘游戏已重启’标记")


class HostOwnershipTests(unittest.TestCase):
    class _Host:
        def __init__(self, running=True, started_at=100.0):
            self.running = running
            self.started_at = started_at
            self.species = 643
            self.seed = "8A6D76BA105B7DA3"
            self.stop_calls = 0

        def stop(self):
            self.stop_calls += 1
            self.running = False

    class _InlineThread:
        def __init__(self, target=None, *a, **k):
            self._target = target

        def start(self):
            self._target()

    def _api(self, host, session_trips, trip_started, floor=90.0):
        api = object.__new__(app_mod.Api)
        api.host = host
        api.engine = SimpleNamespace(
            profile={"id": "p1", "name": "测试", "species": 643, "seed": "8A6D76BA105B7DA3"},
            session_trips=session_trips,
            trip_started=trip_started,
        )
        api.settings = {"host": {"auto_start": True}}
        api._host_lock = threading.Lock()
        api._host_run_floor = floor
        api.logs = []
        api.started = []
        api.log = lambda level, msg, **kw: api.logs.append((level, msg))

        def host_start(pid):
            api.started.append(pid)
            host.running = True
            host.started_at = trip_started + 10.0
            return {"ok": True}

        api.host_start = host_start
        return api

    def test_first_trip_may_reuse_prestarted_host(self) -> None:
        host = self._Host(running=True, started_at=100.0)
        api = self._api(host, session_trips=0, trip_started=101.0, floor=90.0)
        self.assertTrue(api._host_current_for_trip())
        with patch.object(app_mod.threading, "Thread", self._InlineThread):
            api._ensure_host()
        self.assertEqual(host.stop_calls, 0)
        self.assertEqual(api.started, [], "首趟预开房不应被白白杀掉重开")

    def test_host_from_previous_trip_is_stopped_and_reopened(self) -> None:
        host = self._Host(running=True, started_at=100.0)
        api = self._api(host, session_trips=1, trip_started=200.0, floor=90.0)
        self.assertFalse(api._host_current_for_trip())
        with patch.object(app_mod.threading, "Thread", self._InlineThread), \
                patch.object(app_mod.time, "sleep", lambda s: None):
            api._ensure_host()
        self.assertEqual(host.stop_calls, 1, "上一趟的旧开房进程必须先结束")
        self.assertEqual(api.started, ["p1"], "随后才启动当前趟的新房间")
        self.assertTrue(any("旧房间" in msg for _, msg in api.logs))

    def test_host_left_from_previous_run_is_not_reused(self) -> None:
        host = self._Host(running=True, started_at=10.0)
        api = self._api(host, session_trips=0, trip_started=101.0, floor=90.0)
        self.assertFalse(api._host_current_for_trip(),
                         "新开始后，上一次运行留下的旧房间不能当作本次预开房")
        with patch.object(app_mod.threading, "Thread", self._InlineThread), \
                patch.object(app_mod.time, "sleep", lambda s: None):
            api._ensure_host()
        self.assertEqual(host.stop_calls, 1)
        self.assertEqual(api.started, ["p1"])

    def test_new_run_sets_room_floor_but_duplicate_start_does_not(self) -> None:
        """新开始会记下时刻以便识别旧进程；运行中重复点开始不能改它误杀合法房间。"""
        api = object.__new__(app_mod.Api)
        api._profile = lambda pid: {"id": pid, "name": "测试", "species": 643,
                                    "seed": "8A6D76BA105B7DA3"}
        api.capture = SimpleNamespace(has_signal=lambda: True)
        api.logs = []
        api.log = lambda level, msg, **kw: api.logs.append((level, msg))
        api._load_stat = lambda profile: None
        api._error_last_text = "old"
        api.settings = {"host": {"auto_start": False}}
        api.host = SimpleNamespace(running=False, species=0, seed="")
        api._host_run_floor = 0.0
        engine = SimpleNamespace(running=False, status=lambda: {})
        engine.start = lambda *a, **k: True
        api.engine = engine
        with patch.object(app_mod.time, "time", return_value=500.0):
            self.assertTrue(api.engine_start("p1", dry_run=True).get("ok"))
        self.assertEqual(api._host_run_floor, 500.0)
        engine.running = True
        with patch.object(app_mod.time, "time", return_value=900.0):
            api.engine_start("p1", dry_run=True)
        self.assertEqual(api._host_run_floor, 500.0,
                         "运行中的重复开始不能把当前合法房间判成上一趟旧进程")


if __name__ == "__main__":
    unittest.main()
