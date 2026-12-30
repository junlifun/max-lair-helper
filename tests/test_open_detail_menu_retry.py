"""v0.4.14-v6：结算列表入场动画吞掉第一次 A 时，安全地重试一次开菜单。

只有像素锚点确认画面仍是原结算列表才允许重按；OCR 漏读已打开的菜单时，
即使像素发生变化也绝不重按 A（第二下可能选中菜单项）。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.engine import Engine  # noqa: E402


def _detail_engine() -> Engine:
    e = Engine.__new__(Engine)
    e.logs = []
    e.presses = []
    e.on_log = lambda level, message, **data: e.logs.append((level, message))
    e.menu_ocr = False
    e.detail = False
    # 模拟结算列表右侧区域。菜单/光标变化都通过这份像素状态体现。
    e.pixels = np.zeros((8, 8), dtype=np.int16)
    e.list_pixels = e.pixels.copy()
    e.menu_pixels = np.full((8, 8), 10, dtype=np.int16)
    e.after_down = np.full((8, 8), 22, dtype=np.int16)
    e.screen = np.zeros((16, 16, 3), dtype=np.int16)
    e.menu_screen = np.full((16, 16, 3), 60, dtype=np.int16)
    e.popup_screen = e.screen.copy()
    e.popup_screen[4:12, 4:12] = 120  # 例如别处弹出确认框：改变整屏，但不一定改变菜单ROI
    e._stable = lambda *a, **kw: True
    e._sleep = lambda *a, **kw: None
    e._check = lambda: None
    e._dump_frame = lambda tag: e.logs.append(("dump", tag))
    e._menu_pixels = lambda: e.pixels.copy()
    e._screen_pixels = lambda: e.screen.copy()
    e._settle_menu_open = lambda: bool(e.menu_ocr)
    e._settle_list_here = lambda: True
    e._leave_ask_here = lambda: False
    e._ocr_here = lambda *a, **kw: "名字" if e.detail and a and a[0] == "summary_panel" else ""

    def press(key, note="", wait_ms=0, **kw):
        e.presses.append(key)
        if key == "A" and "重新打开宝可梦菜单" in note:
            e.pixels = e.menu_pixels.copy()
            e.screen = e.menu_screen.copy()
            e.menu_ocr = True
        elif key == "DOWN":
            e.pixels = e.after_down.copy()
        elif key == "A" and "进入查看能力" in note:
            e.detail = True

    def wait_text(roi, keywords, timeout, **kw):
        if roi == "settle_menu":
            return "查看能力" if e.menu_ocr else ""
        if roi == "summary_panel":
            return "名字" if e.detail else ""
        return ""

    e.press = press
    e._wait_text = wait_text
    return e


class OpenDetailMenuRetryTests(unittest.TestCase):
    def test_first_a_swallowed_then_retry_once_opens_menu_and_detail(self) -> None:
        e = _detail_engine()
        # 第一次 A 被吞：光标和画面都还是原列表，所以允许同样的 A 重试一次。
        original_press = e.press
        first = {"done": False}

        def press(key, note="", wait_ms=0, **kw):
            if key == "A" and note == "打开宝可梦菜单" and not first["done"]:
                first["done"] = True
                e.presses.append(key)  # 第一次未生效，像素/菜单状态都不变
                return
            original_press(key, note=note, wait_ms=wait_ms, **kw)

        e.press = press
        self.assertTrue(Engine._open_detail(e))
        self.assertEqual(e.presses, ["A", "A", "DOWN", "A"])
        self.assertTrue(any("只重按同一个 A 一次" in msg for _, msg in e.logs))

    def test_pixels_changed_but_menu_ocr_missed_never_presses_a_again(self) -> None:
        e = _detail_engine()
        original_press = e.press

        def press(key, note="", wait_ms=0, **kw):
            if key == "A" and note == "打开宝可梦菜单":
                e.presses.append(key)
                e.pixels = e.menu_pixels.copy()  # 菜单其实已弹出，但 OCR 没读到
                e.screen = e.menu_screen.copy()
                return
            original_press(key, note=note, wait_ms=wait_ms, **kw)

        e.press = press
        self.assertFalse(Engine._open_detail(e))
        self.assertEqual(e.presses, ["A"])
        self.assertTrue(any("为安全不重按 A" in msg for _, msg in e.logs))

    def test_confirmation_popup_outside_menu_roi_blocks_retry(self) -> None:
        e = _detail_engine()
        original_press = e.press

        def press(key, note="", wait_ms=0, **kw):
            if key == "A" and note == "打开宝可梦菜单":
                e.presses.append(key)
                # 右侧菜单ROI像素没变，但整屏别的位置弹出确认信息 → “页面已不同”，禁止补按。
                e.screen = e.popup_screen.copy()
                return
            original_press(key, note=note, wait_ms=wait_ms, **kw)

        e.press = press
        self.assertFalse(Engine._open_detail(e))
        self.assertEqual(e.presses, ["A"])
        self.assertTrue(any("为安全不重按 A" in msg for _, msg in e.logs))

    def test_unchanged_list_retries_only_once_never_loops(self) -> None:
        e = _detail_engine()
        original_press = e.press

        def press(key, note="", wait_ms=0, **kw):
            if key == "A":
                e.presses.append(key)  # 两次 A 都被吞，画面均维持原列表
                return
            original_press(key, note=note, wait_ms=wait_ms, **kw)

        e.press = press
        self.assertFalse(Engine._open_detail(e))
        self.assertEqual(e.presses, ["A", "A"])
        self.assertTrue(any(tag == "menu_fail" for _, tag in e.logs))

    def test_unstable_list_never_sends_any_key(self) -> None:
        e = _detail_engine()
        e._stable = lambda *a, **kw: False
        self.assertFalse(Engine._open_detail(e))
        self.assertEqual(e.presses, [])
        self.assertTrue(any(tag == "menu_unstable" for _, tag in e.logs))


if __name__ == "__main__":
    unittest.main()
