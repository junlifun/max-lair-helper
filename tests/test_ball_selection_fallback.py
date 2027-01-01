# -*- coding: utf-8 -*-
"""选球保底与球名识别。

用户确认的规则（2026-12-31）：
- 指定球找得到 → 投指定球；
- 找不到指定球、但读到了别的球名 → 直接投已识别到的球；
- 某一个位置读不出球名不能停，必须继续扫完球列表；
- 只有整圈都读不到任何球名，才不能按“第一颗”猜，安全停止、一个球都不投。

实战截图里当前球是「竞赛球×700」，旧球名表没有「竞赛球」，OCR 原文明明读到了
「竞赛球×」却被判成空串；v8 又在单个位置读空时提前停止。本测试覆盖：
1. 移动后瞬时读空，原地重试直到读出目标球；
2. 某个位置读空时继续往后扫，不因一个球名读不出而停；
3. 目标真实缺失时，绕圈结束仍使用当前已识别到的球；
4. 整圈完全读不到球名才停止；
5. 球名表包含竞赛球、贵重球、公园球。
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.engine import BALL_NAMES, Engine, StopRequested  # noqa: E402


def _paired(*names: str):
    """每个位置连续读两次同名，模拟球名稳定后的两次确认。"""
    for name in names:
        yield name
        yield name


def _ball_engine(names) -> Engine:
    e = Engine.__new__(Engine)
    e._last_ball = ""
    e.last_error = ""
    e.logs = []
    e.pressed = []
    e.dumped = []
    e.log = lambda level, message, **data: e.logs.append((level, message))
    if callable(names):
        e._read_ball_name = names
    else:
        it = iter(names)
        e._read_ball_name = lambda fresh=False: next(it)
    e.press = lambda buttons, **kw: e.pressed.append(buttons)
    e._sleep = lambda ms: None
    e._dump_frame = lambda tag: e.dumped.append(tag)
    return e


def _scan_engine(settled_names) -> Engine:
    """用“每次移动后稳定读出的球名”序列测试扫描策略（读空用空串表示）。"""
    e = _ball_engine(lambda fresh=False: "")
    it = iter(settled_names)
    e._read_ball_name_settled = lambda timeout=1.2, min_wait=0.0: next(it, "")
    return e


class BallSelectionFallbackTests(unittest.TestCase):
    def test_finds_requested_ball(self) -> None:
        e = _ball_engine(iter(_paired("精灵球")))
        self.assertEqual(Engine._choose_ball_for_throw(e, "精灵球", "right"), "精灵球")
        self.assertEqual(e._last_ball, "精灵球")
        self.assertEqual(e.pressed, [])
        self.assertFalse(any(lvl == "error" for lvl, _ in e.logs))

    def test_after_move_retries_empty_ocr_and_finds_requested_ball(self) -> None:
        # 打开时停在精灵球；按一次右键后的头两次读帧是空串，随后稳定读到月亮球。
        e = _ball_engine(lambda fresh=False: "")
        raw = iter(["精灵球", "精灵球", "", "", "月亮球", "月亮球"])
        e._read_ball_name = lambda fresh=False: next(raw)
        self.assertEqual(Engine._choose_ball_for_throw(e, "月亮球", "right"), "月亮球")
        self.assertEqual(e._last_ball, "月亮球")
        self.assertEqual(e.pressed, ["RIGHT"], "读出月亮球后不能再多按方向键")
        self.assertEqual(e.dumped, [])
        self.assertTrue(any("识别到「月亮球」" in msg for _, msg in e.logs))
        self.assertFalse(any(lvl == "error" for lvl, _ in e.logs))

    def test_unreadable_position_does_not_stop_and_target_found_later(self) -> None:
        # 中间有一个球的位置读不出名字；必须继续往后扫到目标「友友球」。
        e = _scan_engine(["精灵球", "", "", "竞赛球", "友友球"])
        self.assertEqual(Engine._choose_ball_for_throw(e, "友友球", "right"), "友友球")
        self.assertEqual(e.pressed, ["RIGHT"] * 4)
        self.assertFalse(any(lvl == "error" for lvl, _ in e.logs))

    def test_requested_ball_missing_falls_back_to_recognized_ball(self) -> None:
        # 球列表只有两种球，目标「大师球」不在其中；绕一圈后回到第一颗。
        e = _ball_engine(iter(_paired("超级球", "高级球", "超级球")))
        self.assertEqual(Engine._choose_ball_for_throw(e, "大师球", "right"), "超级球")
        self.assertEqual(e._last_ball, "超级球")
        self.assertEqual(e.pressed, ["RIGHT", "RIGHT"])
        self.assertEqual(e.dumped, ["ball_pick_miss"])
        self.assertTrue(any(lvl == "warn" and "改用已识别球「超级球」" in msg
                            for lvl, msg in e.logs))
        self.assertFalse(any(lvl == "error" for lvl, _ in e.logs))

    def test_target_missing_some_positions_unreadable_still_uses_recognized_ball(self) -> None:
        # 目标不在列表里，中间还有读空的位置；不能停，绕回已读过的球就用它。
        e = _scan_engine(["精灵球", "", "超级球", "", "精灵球"])
        self.assertEqual(Engine._choose_ball_for_throw(e, "大师球", "right"), "精灵球")
        self.assertEqual(e._last_ball, "精灵球")
        self.assertEqual(e.pressed, ["RIGHT"] * 4)
        self.assertEqual(e.dumped, ["ball_pick_miss"])
        self.assertFalse(any(lvl == "error" for lvl, _ in e.logs))

    def test_no_recognized_ball_at_all_stops_without_throwing(self) -> None:
        # 整圈都读不到球名：不能停得太早，也不能按 A 盲投。
        e = _scan_engine([""])
        with self.assertRaises(StopRequested):
            Engine._choose_ball_for_throw(e, "大师球", "right")
        self.assertIn("读不到当前球名", e.last_error)
        self.assertIn("已停止", e.last_error)
        self.assertNotIn("A", e.pressed, "读不到球名时绝不能按 A 投球")
        self.assertEqual(e.dumped, ["ball_pick_unreadable"])
        self.assertEqual(e._last_ball, "")
        self.assertEqual(len(e.pressed), len(BALL_NAMES) + 4,
                         "读到整圈都没有球名后才停止")

    def test_unknown_configured_ball_uses_recognized_ball(self) -> None:
        e = _ball_engine(iter(_paired("高级球")))
        # 未知球名也不能直接停；读到当前球名后按“球种不限”继续。
        self.assertEqual(Engine._choose_ball_for_throw(e, "不存在的球", "right"), "高级球")
        self.assertEqual(e._last_ball, "高级球")
        self.assertEqual(e.pressed, [], "当前球已识别时不需要多按方向键")
        self.assertEqual(e.dumped, ["ball_pick_miss"])
        self.assertTrue(any("不在已知球名中" in msg for _, msg in e.logs))

    def test_ball_vocabulary_includes_sport_cherish_and_park_balls(self) -> None:
        for name in ("竞赛球", "贵重球", "公园球"):
            self.assertIn(name, BALL_NAMES)

    def test_ui_ball_picker_matches_engine_vocabulary(self) -> None:
        root = Path(__file__).resolve().parents[1]
        js = (root / "ui" / "app.js").read_text(encoding="utf-8")
        start = js.index("const BALLS = [")
        block = js[start:js.index("];", start)]
        ui_names = re.findall(r'\["([^"]+)"', block)
        self.assertEqual(set(ui_names), set(BALL_NAMES),
                         "界面选球器与引擎球名表必须一致，别只补一处")
        for name in ("竞赛球", "贵重球", "公园球"):
            self.assertIn(name, ui_names)

    def test_raw_competition_ball_from_real_screenshot_is_recognized(self) -> None:
        # 真实排查截图的 OCR 原文就是「竞赛球×」；旧名单不含竞赛球，返回空串后误停。
        e = Engine.__new__(Engine)
        e._last_see = {"ball_name": {"raw": "竞赛球×700"}}
        e._ocr_here = lambda roi, keywords, force=False: ""
        self.assertEqual(Engine._read_ball_name(e), "竞赛球")

    def test_settled_reader_retries_with_fresh_ocr_until_two_matching_reads(self) -> None:
        e = Engine.__new__(Engine)
        e.logs = []
        e.dumped = []
        e._last_ball = ""
        e.last_error = ""
        seq = iter(["", "", "月亮球", "月亮球"])
        calls = []

        def reader(fresh=False):
            calls.append(fresh)
            return next(seq)

        e._read_ball_name = reader
        e._sleep = lambda ms: None
        self.assertEqual(Engine._read_ball_name_settled(e, timeout=1.5), "月亮球")
        self.assertEqual(calls, [True, True, True, True])

    def test_fresh_ball_read_forces_ocr_cache_bypass(self) -> None:
        e = Engine.__new__(Engine)
        e._last_see = {"ball_name": {"raw": "月亮球"}}
        calls = []

        def fake_ocr(roi, keywords, force=False):
            calls.append((roi, tuple(keywords), force))
            return ""

        e._ocr_here = fake_ocr
        self.assertEqual(Engine._read_ball_name(e, fresh=True), "月亮球")
        self.assertEqual(calls, [("ball_name", (), True)])


if __name__ == "__main__":
    unittest.main()
