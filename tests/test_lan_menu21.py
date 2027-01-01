# -*- coding: utf-8 -*-
"""21 系列参考图的视觉判据：21-1 基准、红底菜单光标、OPTION 与成功白框。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.lan_ui import (  # noqa: E402
    SETTINGS_CELL, dialog_overlay_state, menu_state, white_panel_ratio,
)
from core.observer import Observer  # noqa: E402
from core.ocr import ROI, OcrReader  # noqa: E402
from core.templates import TemplateSet  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "lan21"


def _image(prefix: str) -> np.ndarray:
    p = next(FIX.glob(prefix + "*.jpg"))
    im = cv2.imdecode(np.fromfile(str(p), dtype=np.uint8), cv2.IMREAD_COLOR)
    assert im is not None, p
    return im


class LanMenuVisionTests(unittest.TestCase):
    def test_reference_templates_only_hit_their_reference_pages(self):
        ts = TemplateSet(ROOT / "resources" / "labels")
        expect = {
            "21-1": "初始画面21",
            "21-2": "",
            "21-3": "",
            "21-4": "选项标题21",
            "21-5": "选项标题21",
            "21-6": "成功白框21",
            "21-7": "",
        }
        for prefix, want in expect.items():
            res = ts.match_many(_image(prefix), ("初始画面21", "选项标题21", "成功白框21"))
            hits = [k for k, v in res.items() if v.hit]
            self.assertEqual(hits, [want] if want else [], (prefix, {k: v.score for k, v in res.items()}))

    def test_menu_cursor_is_located_by_darkened_cell_not_key_count(self):
        top_left = menu_state(_image("21-2"))
        settings = menu_state(_image("21-3"))
        self.assertTrue(top_left["menu"])
        self.assertEqual(top_left["selected"], (0, 0))
        self.assertFalse(top_left["settings_selected"])
        self.assertGreater(top_left["red_ratio"], 0.45)
        self.assertTrue(settings["menu"])
        self.assertEqual(settings["selected"], SETTINGS_CELL)
        self.assertTrue(settings["settings_selected"])
        # 21-3/21-7 的右下「设置」格实测平均亮度约 28~35，其余 9 格 >190。
        self.assertLess(settings["cells"][9], 60.0)
        self.assertEqual(sum(1 for v in settings["cells"] if v > 150.0), 9)
        self.assertEqual(menu_state(_image("21-7"))["selected"], SETTINGS_CELL)

    def test_menu_detector_rejects_initial_option_and_success_screens(self):
        for prefix in ("21-1", "21-4", "21-5", "21-6"):
            st = menu_state(_image(prefix))
            self.assertFalse(st["menu"], prefix)
            self.assertIsNone(st["selected"], prefix)

    def test_initial_baseline_has_no_dialog_while_other_pages_have_a_box(self):
        initial = dialog_overlay_state(_image("21-1"))
        self.assertFalse(initial["present"])
        self.assertEqual(initial["dark_ratio"], 0.0)
        self.assertEqual(initial["white_ratio"], 0.0)
        for prefix in ("21-2", "21-3", "21-4", "21-5", "21-6", "21-7"):
            self.assertTrue(dialog_overlay_state(_image(prefix))["present"], prefix)

    def test_success_is_a_large_white_panel_not_a_small_dialog(self):
        self.assertGreater(white_panel_ratio(_image("21-6")), 0.75)
        for prefix in ("21-1", "21-2", "21-3", "21-4", "21-5", "21-7"):
            self.assertLess(white_panel_ratio(_image(prefix)), 0.30, prefix)

    def test_ocr_rois_read_option_progress_and_success_from_reference_images(self):
        ocr = OcrReader()
        if not ocr.available:
            self.skipTest(f"OCR 不可用：{ocr.error}")
        cases = (
            ("21-4", "lan_option_title", ("OPTION",), True, "OPTION"),
            ("21-5", "lan_progress", ("正在开启局域网模式",), False, "正在开启局域网模式"),
            ("21-6", "lan_success", ("已切换为局域网模式", "局域网模式"), False, "局域网模式"),
        )
        for prefix, roi, words, rec_only, want in cases:
            im = cv2.resize(_image(prefix), (1920, 1080), interpolation=cv2.INTER_AREA)
            info = ocr.probe(im, ROI[roi], words, rec_only=rec_only)
            self.assertIn(want, info["hit"], (prefix, info))

    def test_observer_names_the_new_21_series_pages(self):
        ocr = OcrReader()
        if not ocr.available:
            self.skipTest(f"OCR 不可用：{ocr.error}")
        obs = Observer(ocr, TemplateSet(ROOT / "resources" / "labels"))
        expect = {
            "21-1": "lan_initial",
            "21-2": "lan_menu",
            "21-3": "lan_menu",
            "21-4": "lan_option",
            "21-5": "lan_progress",
            "21-6": "lan_success",
            "21-7": "lan_menu",
        }
        for prefix, want in expect.items():
            out = obs.look(_image(prefix))
            self.assertEqual(out["page"], want, (prefix, out))
        self.assertIn("设置", obs.look(_image("21-3"))["label"])
        self.assertIn("无任何对话框", obs.look(_image("21-1"))["label"])


if __name__ == "__main__":
    unittest.main()
