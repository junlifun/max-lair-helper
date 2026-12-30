"""v0.4.14-v9：分类型勾选清理，以及新增停机未恢复邮件的内容/开关。"""
from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as app_mod  # noqa: E402
from core import paths  # noqa: E402
from core.settings import DEFAULTS  # noqa: E402


class DiagnosticsSelectionTests(unittest.TestCase):
    def _api(self) -> app_mod.Api:
        api = app_mod.Api.__new__(app_mod.Api)
        api.engine = SimpleNamespace(running=False)
        api.updater = SimpleNamespace(status=lambda: {"status": "idle"})
        api.local_update = SimpleNamespace(_manual=None)
        api.lock = threading.RLock()
        api.logs = [{"id": 1, "message": "旧日志"}]
        api.log_seq = 1
        return api

    def _touch(self, p: Path, data: bytes) -> None:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def test_categories_have_clear_descriptions_and_new_judge_dir_is_selectable(self) -> None:
        api = self._api()
        with tempfile.TemporaryDirectory() as td, patch.object(paths, "data_dir", return_value=Path(td)):
            info = api.logs_info()
            items = {x["key"]: x for x in info["items"]}
            self.assertEqual(set(items), {"logs", "dialog", "boss_judge", "updates", "captures", "sprites", "webview", "backups"})
            self.assertEqual({k for k, x in items.items() if x["cleanable"]},
                             {"logs", "dialog", "boss_judge", "updates"})
            self.assertTrue(all(x["desc"] for x in info["items"]))
            self.assertIn("不参与闪光判定", items["boss_judge"]["desc"])
            self.assertFalse(items["captures"]["cleanable"])
            self.assertEqual(app_mod.Api._diag_scope_tuple(["dialog", "boss_judge", "dialog"]),
                             ("dialog", "boss_judge"))
            self.assertEqual(app_mod.Api._diag_scope_tuple("all"), ("logs", "dialog", "boss_judge", "updates"))
            for bad in ([], ["captures"], ["logs", "sprites"], ["unknown"], None):
                self.assertEqual(app_mod.Api._diag_scope_tuple(bad), ())

    def test_only_checked_category_is_deleted_and_protected_shots_survive(self) -> None:
        api = self._api()
        with tempfile.TemporaryDirectory() as td, patch.object(paths, "data_dir", return_value=Path(td)):
            root = Path(td)
            log_file = root / "logs" / "engine.log"
            dialog_file = root / "dialog" / "2026-12-22" / "dialog.jsonl"
            judge_file = root / "boss_judge" / "铁火辉夜" / "judge_test.jpg"
            update_file = root / "cache" / "updates" / "update.zip"
            capture_file = root / "captures" / "铁火辉夜" / "shiny_real.jpg"
            self._touch(log_file, b"log-data" * 10)
            self._touch(dialog_file, b"dialog-data")
            self._touch(judge_file, b"judge-image-data")
            self._touch(update_file, b"zip-data")
            self._touch(capture_file, b"real-shiny")
            info = api.logs_info()
            by = {x["key"]: x for x in info["items"]}
            self.assertEqual(by["boss_judge"]["files"], 1)
            self.assertEqual(by["boss_judge"]["bytes"], len(b"judge-image-data"))
            # 只勾选神兽判定截图：其它可清理目录和真实闪光证据全部保留。
            r = api.clear_diagnostics(["boss_judge"])
            self.assertTrue(r["ok"])
            self.assertEqual(r["removed"], 1)
            self.assertFalse(judge_file.exists())
            self.assertTrue(log_file.exists() and dialog_file.exists() and update_file.exists())
            self.assertTrue(capture_file.exists())
            # 只勾选日志+对话：更新缓存和真实闪光图仍保留；本页面内存日志清空。
            r2 = api.clear_diagnostics(["logs", "dialog"])
            self.assertTrue(r2["ok"])
            self.assertFalse(log_file.exists() or dialog_file.exists())
            self.assertTrue(update_file.exists() and capture_file.exists())
            self.assertEqual(len(api.logs), 1)
            self.assertEqual(api.logs[0]["message"], "日志已清空")
            # 受保护/未知范围不能通过API绕过白名单。
            bad = api.clear_diagnostics(["captures"])
            self.assertFalse(bad["ok"])
            self.assertTrue(capture_file.exists())
            bad2 = api.clear_diagnostics(["logs", "captures"])
            self.assertFalse(bad2["ok"])
            self.assertTrue(update_file.exists() and capture_file.exists())
            # 旧API all 包含新增可清理类别，但仍绝不碰真实闪光图。
            r3 = api.clear_diagnostics("all")
            self.assertTrue(r3["ok"])
            self.assertFalse(update_file.exists())
            self.assertTrue(capture_file.exists())


class StoppedUnrecoveredEmailTests(unittest.TestCase):
    def _api(self) -> tuple[app_mod.Api, SimpleNamespace, list[tuple]]:
        api = app_mod.Api.__new__(app_mod.Api)
        cfg = {
            "enabled": True, "type": "email",
            "on_boss_shiny": True, "on_normal_shiny": True,
            "on_incomplete": True, "on_stopped_unrecovered": True,
            "email": {"smtp": "smtp.qq.com", "port": 465, "user": "a@qq.com",
                      "auth_code": "x", "to": "b@qq.com"},
        }
        api.settings = {"notify": cfg}
        api.logs = []
        api.log = lambda level, message, **data: api.logs.append((level, message))
        api.engine = SimpleNamespace(
            profile={"name": "铁火辉夜", "species": 797, "seed": "9A46B928CD0DB142"},
            trips=49, _auto_recover=True, _notified=set(),
        )
        calls: list[tuple] = []
        api._notify_detached = lambda cfg, subject, body, image="": (calls.append((cfg, subject, body, image)), True)[1]
        return api, api.settings["notify"], calls

    def test_new_toggle_defaults_on_and_stopped_mail_has_reason_and_state(self) -> None:
        self.assertTrue(DEFAULTS["notify"]["on_stopped_unrecovered"])
        api, cfg, calls = self._api()
        app_mod.Api._on_notify(api, "stopped_unrecovered", "", 0.0, False, "卡住：测试原因")
        self.assertEqual(len(calls), 1)
        _, subject, body, image = calls[0]
        self.assertIn("异常停止", subject)
        self.assertIn("没有重启游戏来继续", body)
        self.assertIn("卡住：测试原因", body)
        self.assertIn("自动重开游戏开关：开", body)
        self.assertIn("神兽闪停手：否", body)
        self.assertEqual(image, "")

    def test_stopped_mail_respects_toggle(self) -> None:
        api, cfg, calls = self._api()
        cfg["on_stopped_unrecovered"] = False
        app_mod.Api._on_notify(api, "stopped_unrecovered", "", 0.0, False, "原因")
        self.assertEqual(calls, [])

    def test_enabled_special_alert_prevents_duplicate_but_disabled_one_falls_back(self) -> None:
        api, cfg, calls = self._api()
        api.engine._notified = {
            ("incomplete", "", 0, True),
            ("stopped_unrecovered", "", 0, False),
        }
        # 「闪光检查未完成」开着：专属邮件已覆盖，不再发第二封通用停机邮件。
        app_mod.Api._on_notify(api, "stopped_unrecovered", "", 0.0, True, "检查未完成")
        self.assertEqual(calls, [])
        # 用户关闭专属「闪光检查未完成」，只保留新的兜底开关：必须由兜底邮件接住。
        cfg["on_incomplete"] = False
        app_mod.Api._on_notify(api, "stopped_unrecovered", "", 0.0, True, "检查未完成")
        self.assertEqual(len(calls), 1)
        self.assertIn("异常停止", calls[0][1])
        self.assertIn("神兽闪停手：是", calls[0][2])


if __name__ == "__main__":
    unittest.main()
