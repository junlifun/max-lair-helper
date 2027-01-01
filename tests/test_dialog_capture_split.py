# -*- coding: utf-8 -*-
"""对话采集拆分：截图 jpg 与 JSONL 日志独立开关；旧 enabled 设置迁移。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app as app_mod  # noqa: E402
from core import paths, settings as settings_mod  # noqa: E402
from core.engine import Engine  # noqa: E402


def _engine() -> Engine:
    e = Engine.__new__(Engine)
    e._dlg_screenshot = False
    e._dlg_log = False
    e._dlg_enabled = False
    e._dlg_last_norm = ""
    e._dlg_last_t = 0.0
    e._dlg_seq = 0
    e.latest_dialog = {}
    e.trips = 0
    e.profile = {}
    e.state = "测试页"
    e._now = lambda: 123.456
    return e


class SettingsMigrationTests(unittest.TestCase):
    def test_old_dialog_enabled_true_migrates_to_both_switches(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "settings.json"
            p.write_text(json.dumps({"dialog": {"enabled": True}}), encoding="utf-8")
            with patch.object(settings_mod, "SETTINGS_FILE", p):
                d = settings_mod.load()
        self.assertTrue(d["dialog"]["screenshot"])
        self.assertTrue(d["dialog"]["log"])
        self.assertTrue(d["dialog"]["enabled"])

    def test_old_dialog_disabled_migrates_to_both_off(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "settings.json"
            p.write_text(json.dumps({"dialog": {"enabled": False}}), encoding="utf-8")
            with patch.object(settings_mod, "SETTINGS_FILE", p):
                d = settings_mod.load()
        self.assertFalse(d["dialog"]["screenshot"])
        self.assertFalse(d["dialog"]["log"])


class DialogOutputTests(unittest.TestCase):
    def _record(self, shot: bool, log: bool):
        e = _engine()
        e.set_dialog_capture(shot, log)
        band = np.zeros((36, 180, 3), dtype=np.uint8)
        e._dialog_record("测试对话正文", "dark", band, 0.0, 99.0)
        return e

    def test_screenshot_only_writes_jpg_without_jsonl(self):
        with tempfile.TemporaryDirectory() as td, \
                patch.object(paths, "dialog_dir", return_value=Path(td)):
            e = self._record(True, False)
            jpgs = list(Path(td).rglob("*.jpg"))
            logs = list(Path(td).rglob("dialog.jsonl"))
        self.assertEqual(len(jpgs), 1)
        self.assertEqual(logs, [], "只开截图不能生成对话日志")
        self.assertTrue(e._dlg_screenshot and not e._dlg_log)
        self.assertEqual(e.latest_dialog["text"], "测试对话正文")

    def test_log_only_writes_jsonl_with_empty_image_name(self):
        with tempfile.TemporaryDirectory() as td, \
                patch.object(paths, "dialog_dir", return_value=Path(td)):
            e = self._record(False, True)
            jpgs = list(Path(td).rglob("*.jpg"))
            logs = list(Path(td).rglob("dialog.jsonl"))
            row = json.loads(logs[0].read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(jpgs, [], "只开日志不能保存对话截图")
        self.assertEqual(len(logs), 1)
        self.assertEqual(row["text"], "测试对话正文")
        self.assertEqual(row["img"], "")
        self.assertTrue(e._dlg_log and not e._dlg_screenshot)

    def test_both_off_writes_nothing(self):
        with tempfile.TemporaryDirectory() as td, \
                patch.object(paths, "dialog_dir", return_value=Path(td)):
            e = self._record(False, False)
            files = list(Path(td).rglob("*"))
        self.assertEqual(files, [])
        self.assertFalse(e._dlg_enabled)

    def test_end_marker_only_when_log_switch_is_on(self):
        with tempfile.TemporaryDirectory() as td, \
                patch.object(paths, "dialog_dir", return_value=Path(td)):
            e = _engine()
            e.set_dialog_capture(True, False)
            e._dlg_last_norm = "旧句子"
            e._dialog_mark_end(99.0)
            self.assertEqual(list(Path(td).rglob("dialog.jsonl")), [])
            e.set_dialog_capture(False, True)
            e._dlg_last_norm = "旧句子"
            e._dialog_mark_end(99.0)
            logs = list(Path(td).rglob("dialog.jsonl"))
            self.assertEqual(len(logs), 1)
            row = json.loads(logs[0].read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(row["kind"], "end")

    def test_legacy_single_argument_turns_both_on_or_off(self):
        e = _engine()
        e.set_dialog_capture(True)
        self.assertTrue(e._dlg_screenshot and e._dlg_log)
        e.set_dialog_capture(False)
        self.assertFalse(e._dlg_screenshot or e._dlg_log or e._dlg_enabled)


class DialogApiAndUiTests(unittest.TestCase):
    def _api(self):
        api = object.__new__(app_mod.Api)
        api.engine = Mock()
        api.logs = []
        api.log = lambda level, message, **kw: api.logs.append((level, message))
        return api

    def test_api_saves_and_applies_two_switches_independently(self):
        api = self._api()
        saved = {"dialog": {"enabled": True, "screenshot": True, "log": False}}
        with patch.object(app_mod.settings_mod, "save", return_value=saved) as save:
            out = app_mod.Api.dialog_capture(api, True, False)
        self.assertTrue(out["ok"])
        self.assertEqual(out["screenshot"], True)
        self.assertEqual(out["log"], False)
        save.assert_called_once_with({"dialog": {
            "enabled": True, "screenshot": True, "log": False}})
        api.engine.set_dialog_capture.assert_called_once_with(True, False)
        self.assertIn("截图已开启，日志已关闭", api.logs[-1][1])

    def test_api_legacy_one_arg_keeps_both_on_behavior(self):
        api = self._api()
        with patch.object(app_mod.settings_mod, "save", return_value={"dialog": {}}):
            out = app_mod.Api.dialog_capture(api, False)
        self.assertEqual((out["screenshot"], out["log"], out["enabled"]), (False, False, False))
        api.engine.set_dialog_capture.assert_called_once_with(False, False)

    def test_debug_ui_has_two_dialog_switches_and_running_spinner_styles(self):
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
        css = (ROOT / "ui" / "style.css").read_text(encoding="utf-8")
        self.assertIn('id="swDialogShot"', html)
        self.assertIn('id="swDialogLog"', html)
        self.assertIn("对话采集：保存截图", html)
        self.assertIn("对话采集：写入日志", html)
        self.assertNotIn('id="swDialogCap"', html)
        self.assertIn('api("dialog_capture", [shotOn, logOn])', js)
        self.assertIn("swDialogShot", js)
        self.assertIn("swDialogLog", js)
        for token in (
            '#btnDebugLan[data-running="1"]',
            "background:#C43A52 !important;color:#FFFFFF !important;",
            "animation:spin .75s linear infinite;",
            "#btnDebugLan[data-running=\"1\"]::before",
        ):
            self.assertIn(token, css)
        self.assertIn('lanDbgBtn.dataset.running = viewRunning ? "1" : ""', js)
        self.assertIn("const viewRunning = !!job.running || !!S.debugLanLocalRunning;", js)


if __name__ == "__main__":
    unittest.main()
