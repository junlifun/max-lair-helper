# -*- coding: utf-8 -*-
"""极简悬浮窗纯布局测试：不创建窗口、不移动鼠标、不接触自动化。"""
from __future__ import annotations

import inspect
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.floating_window import FloatingWindow, compute_layout, drag_target


class FloatingLayoutTests(unittest.TestCase):
    WORK = (0, 0, 1920, 1040)  # 主屏工作区（已排除任务栏）

    def test_all_states_are_the_same_two_line_capsule_with_large_radius(self):
        # 空闲/停止、运行、暂停、悬停都使用同一个原生形状；悬停只改页面内部图层。
        self.assertEqual(compute_layout(1.0, self.WORK, 1904, 16), (1604, 16, 300, 64, 32))
        self.assertEqual([p for p in inspect.signature(compute_layout).parameters],
                         ["scale", "work", "anchor_right", "anchor_top"])
        self.assertFalse(hasattr(FloatingWindow, "configure"))

    def test_dpi_scaling_uses_physical_pixels(self):
        x, y, w, h, r = compute_layout(1.5, (0, 0, 2880, 1560), 2856, 24)
        self.assertEqual((w, h, r), (450, 96, 48))
        self.assertEqual(x + w, 2856)
        self.assertEqual(r, h // 2)

    def test_layout_never_needs_more_height_near_bottom(self):
        x, y, w, h, _ = compute_layout(1.0, self.WORK, 1000, 1010)
        self.assertEqual((x, y, w, h), (700, 976, 300, 64))
        self.assertLessEqual(y + h, self.WORK[3])
        self.assertLessEqual(x + w, self.WORK[2])

    def test_partially_offscreen_anchor_is_clamped_to_work_area(self):
        x, y, w, h, _ = compute_layout(1.0, self.WORK, 2600, -30)
        self.assertEqual((x, y), (1620, 0))
        self.assertTrue(x >= self.WORK[0] and x + w <= self.WORK[2])

    def test_negative_coordinate_secondary_monitor(self):
        work = (-1920, 0, 0, 1040)
        x, y, w, h, r = compute_layout(1.0, work, -16, 16)
        self.assertEqual((x, y, w, h, r), (-316, 16, 300, 64, 32))
        self.assertGreaterEqual(x, work[0])
        self.assertLessEqual(x + w, work[2])

    def test_drag_follows_cursor_delta_in_real_time_and_keeps_size(self):
        virtual = (0, 0, 3840, 1080)
        self.assertEqual(
            drag_target((2244, 16, 300, 64), (2400, 40), (2350, 85), virtual),
            (2194, 61, 300, 64),
        )
        self.assertEqual(
            drag_target((2244, 16, 300, 64), (2400, 40), (2420, 50), virtual),
            (2264, 26, 300, 64),
        )

    def test_drag_can_cross_to_negative_secondary_monitor(self):
        virtual = (-1920, 0, 3840, 1080)
        self.assertEqual(
            drag_target((100, 100, 300, 64), (200, 120), (-1500, 300), virtual),
            (-1600, 280, 300, 64),
        )

    def test_drag_is_clamped_to_virtual_desktop_not_trapped_in_primary(self):
        virtual = (-1920, 0, 3840, 1080)
        self.assertEqual(
            drag_target((2244, 16, 300, 64), (2400, 40), (9000, -500), virtual),
            (1620, 0, 300, 64),
        )
        self.assertEqual(
            drag_target((500, 100, 300, 64), (600, 120), (-9999, 9999), virtual),
            (-1920, 1016, 300, 64),
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
