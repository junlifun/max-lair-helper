# -*- coding: utf-8 -*-
"""已定位性能问题的回归契约：呼吸只合成、热点单行 OCR 真正绕过检测器。"""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class PerformanceContracts(unittest.TestCase):
    def test_running_lamp_breath_only_composited_properties(self):
        css = (ROOT / "ui" / "style.css").read_text(encoding="utf-8")
        self.assertIn("animation:floatLampBreath 2.8s steps(8,end) infinite;will-change:transform,opacity", css)
        keyframes = css[css.index("@keyframes floatLampBreath{"):css.index("@media (prefers-reduced-motion:reduce){.floatpage[data-state=\"run\"] .float-lamp")]
        self.assertNotIn("box-shadow", keyframes)
        self.assertIn("opacity:1;transform:scale(1)", keyframes)
        self.assertIn("opacity:.70;transform:scale(.89)", keyframes)
        self.assertIn("opacity:.90;transform:scale(.96)", keyframes)
        run_rule = css[css.index('.floatpage[data-state="run"] .float-lamp{'):css.index('.floatpage[data-state="pause"]')]
        # 光晕仍是静态的，只随合成层一起缩放；不要恢复逐帧重画阴影。
        self.assertIn("box-shadow:0 0 0 3px rgba(48,209,88,.15),0 0 9px rgba(48,209,88,.40)", run_rule)
        self.assertIn("@media (prefers-reduced-motion:reduce){.floatpage[data-state=\"run\"] .float-lamp{animation:none}}", css)

    def test_ocr_really_disables_angle_classifier_and_can_bypass_detector(self):
        ocr = (ROOT / "core" / "ocr.py").read_text(encoding="utf-8")
        self.assertIn("RapidOCR(use_text_det=True, use_angle_cls=False)", ocr)
        self.assertIn("rec_only: bool = False", ocr)
        self.assertIn("engine.use_text_det = not rec_only", ocr)
        self.assertIn("res, _ = engine(crop)", ocr)
        self.assertNotIn("engine(crop, use_det=False", ocr)
        self.assertIn("engine.use_text_det = previous", ocr)

    def test_only_simple_hot_single_line_rois_use_rec_only(self):
        eng = (ROOT / "core" / "engine.py").read_text(encoding="utf-8")
        self.assertIn('_OCR_REC_ONLY_ROIS = frozenset((\n'
                      '        "reward_title", "reward_next", "ball_name", "battle_escape", "lan_option_title",\n'
                      '    ))', eng)
        self.assertIn("rec_only=roi in self._OCR_REC_ONLY_ROIS", eng)
        # 多行、宽幅、竖排、复杂菜单继续走完整检测流水线。
        assign = next(line for line in eng.splitlines() if line.strip().startswith("_OCR_REC_ONLY_ROIS ="))
        for sensitive in ("swap_opt", "summary_panel", "settle_title", "route_prompt_wide", "dynamax_btn", "battle_cheer"):
            self.assertNotIn(f'"{sensitive}"', assign)


if __name__ == "__main__":
    unittest.main(verbosity=2)
