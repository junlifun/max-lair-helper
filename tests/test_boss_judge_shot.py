"""v0.4.14-v9：神兽判定页面截图是独立调试功能，只写复盘图，不参与判定/按键。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import paths  # noqa: E402
from core.engine import Engine  # noqa: E402
from core.settings import DEFAULTS  # noqa: E402


class BossJudgeShotTests(unittest.TestCase):
    def _engine(self) -> tuple[Engine, list[tuple[str, str]]]:
        e = Engine.__new__(Engine)
        e.profile = {"name": "铁火辉夜", "species": 797}
        e.trips = 2
        e.logs = []
        e.on_log = lambda level, message, **data: e.logs.append((level, message))
        e._frame = lambda: np.full((120, 160, 3), 80, dtype=np.uint8)
        return e, e.logs

    def test_default_off_and_switch_controls_writes(self) -> None:
        self.assertFalse(DEFAULTS["debug"]["boss_judge_shot"])
        e, logs = self._engine()
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"MAXLAIR_DATA_DIR": td}):
            self.assertEqual(Engine._save_boss_judge_shot(e, 1, "铁火辉夜LV"), "")
            self.assertFalse((Path(td) / "boss_judge").exists())
            Engine.set_boss_judge_shot(e, True)
            p1 = Path(Engine._save_boss_judge_shot(e, 1, "铁火辉夜LV"))
            p2 = Path(Engine._save_boss_judge_shot(e, 1, "铁火辉夜LV"))
            self.assertTrue(p1.is_file() and p2.is_file() and p1 != p2)
            self.assertEqual(p1.parent, paths.boss_judge_dir() / "铁火辉夜")
            self.assertTrue(p1.name.startswith("judge_") and p1.suffix == ".jpg")
            im = cv2.imdecode(np.fromfile(str(p1), dtype=np.uint8), cv2.IMREAD_COLOR)
            self.assertEqual(im.shape, (120, 160, 3))
            self.assertTrue(any("神兽判定截图已保存" in msg for _, msg in logs))
            Engine.set_boss_judge_shot(e, False)
            before = len(list((Path(td) / "boss_judge").rglob("*.jpg")))
            self.assertEqual(Engine._save_boss_judge_shot(e, 1, "铁火辉夜LV"), "")
            self.assertEqual(len(list((Path(td) / "boss_judge").rglob("*.jpg"))), before)

    def test_missing_frame_or_write_error_never_breaks_judgement(self) -> None:
        e, logs = self._engine()
        Engine.set_boss_judge_shot(e, True)
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"MAXLAIR_DATA_DIR": td}):
            e._frame = lambda: None
            self.assertEqual(Engine._save_boss_judge_shot(e, 1, "铁火辉夜LV"), "")
            e._frame = lambda: (_ for _ in ()).throw(RuntimeError("frame boom"))
            self.assertEqual(Engine._save_boss_judge_shot(e, 1, "铁火辉夜LV"), "")
            self.assertTrue(any("截图保存失败" in msg for _, msg in logs))


if __name__ == "__main__":
    unittest.main()
