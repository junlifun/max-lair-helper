# -*- coding: utf-8 -*-
"""悬浮窗运行数据：启动即计时的粗进度、单调显示进度、计时开始不重置 UI 时钟。"""
from __future__ import annotations

import sys
import threading
import time
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:  # 开发环境自带 Python 没有 cv2；装有运行时的环境会真正执行以下引擎行为测试。
    import core.engine as engine_mod
    from core.engine import Engine
except ModuleNotFoundError:  # pragma: no cover - 仅在精简测试解释器下走这里
    Engine = None  # type: ignore[assignment]


def _bare_engine() -> Engine:
    e = Engine.__new__(Engine)
    e._paused = threading.Event()
    e._pause_started = 0.0
    e._paused_total = 0.0
    e.step = 0
    e.phase = ""
    e.step_started = 0.0
    e._step_started_active = 0.0
    e._timing_started = False
    e._timing_finished = False
    e._timing_resume = False
    e._timing_plan = None
    e._timing_ops = []
    e._timing_times = []
    e._timing_started_at = 0.0
    e._timing_last_at = 0.0
    e._timing_plan_idx = 0
    e._timing_turn = 0
    e._timing_mismatch = False
    e._progress_floor = 0.0
    e.log = lambda *a, **k: None
    return e


@unittest.skipIf(Engine is None, "当前测试解释器没有安装 cv2，请在带安装版运行时的环境执行引擎行为测试")
class FloatProgressRuntimeTests(unittest.TestCase):
    def test_progress_grows_immediately_after_start_before_depart(self):
        e = _bare_engine()
        e._step_started_active = time.perf_counter() - 12.0
        early = e._progress_pct()
        e._step_started_active = time.perf_counter() - 24.0
        later = e._progress_pct()
        self.assertGreater(early, 0.0)
        self.assertGreater(later, early)
        self.assertLess(later, 10.0)
        self.assertAlmostEqual(early, 7.2 * 12.0 / 47.0, delta=0.15)

    def test_display_progress_never_drops_when_switching_to_learned_timeline(self):
        e = _bare_engine()
        seq = iter([0.3, 1.2, 2.4, 2.0, 1.1, 2.8, 50.0, 100.0])
        e._progress_pct = lambda: next(seq)
        shown = [e._display_progress_pct() for _ in range(8)]
        self.assertEqual(shown, [0.3, 1.2, 2.4, 2.4, 2.4, 2.8, 50.0, 100.0])
        self.assertEqual(shown, sorted(shown))

    def test_timing_begin_does_not_reset_clock_started_at_engine_start(self):
        e = _bare_engine()
        e.profile = {}
        e._ui_clock_started_at = 100.0
        e._stage_ui_started_at = 100.0
        e._session_ui_started_at = 100.0
        e._active_now = lambda: 112.5
        e._timing_begin()
        self.assertEqual(e._ui_clock_started_at, 100.0)
        self.assertEqual(e._stage_ui_started_at, 100.0)
        self.assertEqual(e._session_ui_started_at, 100.0)
        self.assertEqual(e._timing_started_at, 112.5)
        self.assertTrue(e._timing_started)

    def test_timing_begin_initializes_clock_if_entered_from_legacy_resume(self):
        e = _bare_engine()
        e.profile = {}
        e._ui_clock_started_at = 0.0
        e._stage_ui_started_at = 0.0
        e._session_ui_started_at = 0.0
        e._active_now = lambda: 50.0
        e._timing_begin()
        self.assertEqual(e._ui_clock_started_at, 50.0)
        self.assertEqual(e._stage_ui_started_at, 50.0)
        self.assertEqual(e._session_ui_started_at, 50.0)
        self.assertEqual(e._timing_started_at, 50.0)

    def test_new_run_clears_stale_settle_phase_and_96_percent_floor(self):
        e = _bare_engine()
        e.state = "空闲"
        e.phase = "收尾"
        e.step = 4
        e.detail = "上一轮残留"
        e.progress = 96.0
        e._progress_floor = 96.0
        e._progress_at = 123.0
        ui_started = time.perf_counter()
        # 第二次开始时先清上一轮提示与进度，再计算新局；不会沿用旧收尾的 96%。
        e._reset_ui_progress_at(ui_started)
        self.assertEqual(e.state, "准备中")
        self.assertEqual(e.phase, "准备")
        self.assertEqual(e.step, 0)
        self.assertEqual(e.detail, "")
        self.assertEqual(e.progress, 0.0)
        self.assertEqual(e._progress_floor, 0.0)
        self.assertEqual(e._step_started_active, ui_started)
        self.assertLess(e._progress_pct(), 0.2)
        self.assertLess(e._display_progress_pct(), 0.2)

    def test_route_followup_shows_actions_only_when_npc_is_configured(self):
        e = _bare_engine()
        none = {"npc_researcher": "none", "npc_bag": {"mode": "none"}}
        self.assertEqual(e._planned_npc_state(none), "")
        self.assertEqual(e._route_followup_state(none, "决定要走这条路"), "战斗-等待选择技能")
        self.assertEqual(e._route_followup_state(None, ""), "战斗-等待选择技能")
        self.assertEqual(e._route_followup_state(None, "", True), "最终战斗-等待选择技能")
        self.assertEqual(e._route_followup_state(none, "有树果掉在地上"), "路上事件-树果自动回复")

        researcher = {"npc_researcher": "swap", "npc_bag": {"mode": "none"}}
        self.assertEqual(e._planned_npc_state(researcher), "路上事件-研究员换宝可梦")
        self.assertEqual(e._route_followup_state(researcher, "决定要走这条路"), "路上事件-研究员换宝可梦")
        bag = {"npc_researcher": "none", "npc_bag": {"mode": "pick"}}
        self.assertEqual(e._planned_npc_state(bag), "路上事件-背包客按清单选道具")
        both = {"npc_researcher": "swap", "npc_bag": {"mode": "pick"}}
        self.assertEqual(e._planned_npc_state(both), "路上事件-研究员换人/背包客选道具")
        self.assertEqual(e._planned_npc_state(both, only="研究员"), "路上事件-研究员换宝可梦")
        self.assertEqual(e._planned_npc_state(both, only="背包客"), "路上事件-背包客按清单选道具")
        # 实际随机事件 ≠ 方案预设：只预设研究员时随机遇到背包客，不误报为研究员操作。
        self.assertEqual(e._planned_npc_state(researcher, only="背包客"), "")

    def test_route_confirm_updates_state_after_three_seconds_without_extra_press(self):
        e = _bare_engine()
        clock = [1000.0]
        samples = []
        pressed = []
        e._check = lambda: None
        e._ocr_here = lambda roi, words: "route" if roi == "route_prompt" else ""
        e._dialog_text = lambda: ""
        e.say = lambda *a, **k: None

        def fake_press(key, note="", wait_ms=0, **kw):
            pressed.append((key, note))
            clock[0] += wait_ms / 1000.0
            return True

        def fake_sleep(ms):
            clock[0] += ms / 1000.0
            samples.append((clock[0], e.state))

        e.press = fake_press
        e._sleep = fake_sleep
        prev = {"index": 1, "npc_researcher": "none", "npc_bag": {"mode": "none"}}
        with patch.object(engine_mod.time, "time", side_effect=lambda: clock[0]):
            ok = e._stage_route({"index": 1, "route": 1}, prev)
        self.assertTrue(ok)
        # 原有投票只按一次 A，没有新增确认或按键。
        self.assertEqual([x[0] for x in pressed], ["A"])
        # 3 秒前保持选路；到点立即变为等待战斗选技能，之后保持到该方法自然返回。
        confirmed = e._route_followup_at - 3.0
        changed = [(t, s) for t, s in samples if s != "第 1 批·选路"]
        self.assertTrue(changed)
        first_at, first_state = changed[0]
        self.assertEqual(first_state, "战斗-等待选择技能")
        self.assertGreaterEqual(first_at - confirmed, 3.0)
        self.assertLess(first_at - confirmed, 3.3)
        self.assertEqual(e.state, "战斗-等待选择技能")


if __name__ == "__main__":
    unittest.main(verbosity=2)
