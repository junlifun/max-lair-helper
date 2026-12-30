"""v0.4.14-v10：手柄服务/BLE 单次断链的重连重试边界。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.pad import NEUTRAL_REPORT, PadClient  # noqa: E402


class PadRecoveryTests(unittest.TestCase):
    def _call(self, side_effect):
        p = PadClient()
        p._call_once = Mock(side_effect=side_effect)
        return p, p._call_once

    def test_ble_disconnected_reconnects_and_replays_once(self) -> None:
        p, once = self._call([RuntimeError("disconnected"), {"ok": True, "sent": True}])
        with patch("core.pad.time.sleep") as sleep:
            reply = p.call("send", report=NEUTRAL_REPORT.hex())
        self.assertTrue(reply["ok"])
        self.assertEqual(once.call_count, 2)
        self.assertEqual(p.recovery_count, 1)
        sleep.assert_called_once_with(0.8)

    def test_not_advertising_is_retried_once_then_reported_clearly(self) -> None:
        p, once = self._call([
            RuntimeError("no POKELDN-PAD found: is the board powered and running the controller firmware?"),
            {"ok": True},
        ])
        with patch("core.pad.time.sleep"):
            self.assertEqual(p.call("connect"), {"ok": True})
        self.assertEqual(once.call_count, 2)
        self.assertEqual(p.recovery_count, 1)

    def test_repeated_disconnect_reports_clear_final_error_not_silent_loop(self) -> None:
        p, once = self._call([RuntimeError("disconnected"), RuntimeError("disconnected")])
        with patch("core.pad.time.sleep"):
            with self.assertRaises(RuntimeError) as cm:
                p.call("send", report=NEUTRAL_REPORT.hex())
        self.assertEqual(once.call_count, 2)
        self.assertEqual(p.recovery_count, 0)
        self.assertIn("手柄蓝牙连接断开，自动重连失败", str(cm.exception))
        self.assertIn("disconnected", str(cm.exception))

    def test_timeout_or_macro_error_is_never_replayed(self) -> None:
        for message in ("the board did not answer send within 40 s", "unknown request 'play'", "macro error"):
            with self.subTest(message=message):
                p, once = self._call([RuntimeError(message), {"ok": True}])
                with patch("core.pad.time.sleep") as sleep:
                    with self.assertRaises(RuntimeError) as cm:
                        p.call("send", report=NEUTRAL_REPORT.hex())
                self.assertEqual(str(cm.exception), message)
                self.assertEqual(once.call_count, 1)
                self.assertEqual(p.recovery_count, 0)
                sleep.assert_not_called()

    def test_existing_tcp_connection_reset_still_recovers(self) -> None:
        p, once = self._call([ConnectionError("手柄服务断开了连接"), {"ok": True}])
        with patch("core.pad.time.sleep") as sleep:
            reply = p.call("status")
        self.assertTrue(reply["ok"])
        self.assertEqual(once.call_count, 2)
        self.assertEqual(p.recovery_count, 1)
        sleep.assert_called_once_with(0.6)


if __name__ == "__main__":
    unittest.main()
