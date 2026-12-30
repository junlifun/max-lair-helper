"""v0.4.14-v9：异常停机未恢复的游戏级兜底通知边界。"""
from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.engine import Engine, StopRequested  # noqa: E402


def _run_engine(*, dry_run: bool = False) -> tuple[Engine, list[tuple]]:
    e = Engine.__new__(Engine)
    e.profile = {"name": "铁火辉夜", "species": 797, "retry": {}}
    e._alive = threading.Event()
    e._alive.set()
    e._dlg_stop = threading.Event()
    e._finish_requested = False
    e._user_stop_requested = False
    e._dry_run = dry_run
    e._auto_recover = False
    e._safety_stop = False
    e._boss_shiny_hit = False
    e._guard_stop = False
    e._settle_cursor_retry = False
    e._take_fail = False
    e._notified = set()
    e.trips = e.wins = e.fails = e.session_trips = e.session_wins = e.session_fails = 0
    e.recoveries = e.session_recoveries = 0
    e.on_log = lambda *a, **kw: None
    e.on_stat = None
    events: list[tuple] = []
    e.on_notify = lambda *args: events.append(args)
    e._sleep = lambda *a, **kw: None
    return e, events


class UnrecoveredStopNotifyTests(unittest.TestCase):
    def test_unexpected_stop_without_recovery_emits_once(self) -> None:
        e, events = _run_engine()

        def one(profile):
            e.last_error = "卡住：测试原因"
            raise StopRequested

        e._one_adventure = one
        Engine._run(e)
        stopped = [x for x in events if x[0] == "stopped_unrecovered"]
        self.assertEqual(len(stopped), 1)
        self.assertIn("卡住：测试原因", stopped[0][4])
        self.assertEqual(e.state, "空闲")

    def test_manual_stop_does_not_send(self) -> None:
        e, events = _run_engine()
        e._user_stop_requested = True

        def one(profile):
            raise StopRequested

        e._one_adventure = one
        Engine._run(e)
        self.assertFalse(any(x[0] == "stopped_unrecovered" for x in events))

    def test_planned_finish_does_not_send(self) -> None:
        e, events = _run_engine()
        e._finish_requested = True
        e._one_adventure = lambda profile: (_ for _ in ()).throw(AssertionError("不应开始下一趟"))
        Engine._run(e)
        self.assertEqual(events, [])

    def test_dry_run_does_not_send(self) -> None:
        e, events = _run_engine(dry_run=True)

        def one(profile):
            e.last_error = "卡住"
            raise StopRequested

        e._one_adventure = one
        Engine._run(e)
        self.assertEqual(events, [])

    def test_special_incomplete_event_is_reported_for_app_level_dedup(self) -> None:
        e, events = _run_engine()
        e._safety_stop = True
        e._notified = {("incomplete", "", 0, True)}

        def one(profile):
            e.last_error = "没能完整确认闪光情况"
            raise StopRequested

        e._one_adventure = one
        Engine._run(e)
        # 引擎只上报最终停机；app 按当前通知开关决定专属告警是否已覆盖、是否去重。
        stopped = [x for x in events if x[0] == "stopped_unrecovered"]
        self.assertEqual(len(stopped), 1)
        self.assertIn("没能完整确认闪光情况", stopped[0][4])

    def test_successful_game_recovery_continues_without_stop_alert(self) -> None:
        e, events = _run_engine()
        e._auto_recover = True
        calls = []

        def one(profile):
            calls.append(1)
            if len(calls) == 1:
                e.last_error = "卡住"
                raise StopRequested
            e._finish_requested = True  # 恢复成功后完成当前趟，再正常结束停止
            e._door_missed = False
            return True

        e._one_adventure = one
        e._recover_game = lambda: True
        Engine._run(e)
        self.assertEqual(len(calls), 2)
        self.assertEqual(e.recoveries, 1)
        self.assertEqual(events, [])


if __name__ == "__main__":
    unittest.main()
