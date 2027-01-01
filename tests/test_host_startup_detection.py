"""v0.4.14-v11：开房子进程秒退不再误报“已启动”，串口独占给出可操作提示。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.launcher import HostLauncher  # noqa: E402


class _ExitedProc:
    def __init__(self, lines):
        self.stdout = iter(lines)
        self.pid = 424242

    def poll(self):
        return 1

    def wait(self, timeout=None):
        return 1


class _AliveProc:
    pid = 424243
    stdout = iter(())

    def poll(self):
        return None

    def wait(self, timeout=None):
        return None


class HostStartupDetectionTests(unittest.TestCase):
    def test_permission_denied_is_explained_as_exclusive_port(self) -> None:
        raw = (
            "[host] [lair] radio board reset skipped: could not open port 'COM5': PermissionError(13, '拒绝访问。', None, 5)\n"
            "[host] serial.serialutil.SerialException: could not open port 'COM5': PermissionError(13, '拒绝访问。', None, 5)\n"
        )
        msg = HostLauncher.startup_error_from_log(raw)
        self.assertIn("COM5", msg)
        self.assertIn("其他程序独占", msg)
        self.assertIn("串口监视器", msg)
        self.assertIn("拔插", msg)

    def test_missing_port_and_unrelated_trace_do_not_misclassify(self) -> None:
        msg = HostLauncher.startup_error_from_log("serial.serialutil.SerialException: could not open port 'COM7': FileNotFoundError(2)")
        self.assertIn("打不开开房板串口 COM7", msg)
        self.assertNotIn("独占", msg)
        self.assertEqual(HostLauncher.startup_error_from_log("Traceback ... KeyError: nope"), "")
        self.assertEqual(HostLauncher.startup_error_from_log(""), "")

    def test_start_returns_false_when_child_exits_during_grace(self) -> None:
        launcher = HostLauncher()
        settings = {"host": {"use_lan": True, "player_name": "POKELDN", "auto_start": True}, "pad": {}}
        proc = _ExitedProc([
            "[host] [host] --phy auto -> esp32 (POKELDN_RADIO)\n",
            "[host] [lair] radio board reset skipped: could not open port 'COM5': PermissionError(13, '拒绝访问。', None, 5)\n",
            "serial.serialutil.SerialException: could not open port 'COM5': PermissionError(13, '拒绝访问。', None, 5)\n",
        ])
        with patch.object(HostLauncher, "check_boards", return_value={"ok": True, "error": "", "warn": ""}), \
                patch("core.launcher.subprocess.Popen", return_value=proc):
            ok = launcher.start(381, "479DFFB2738C1B9B", settings)
        self.assertFalse(ok)
        self.assertFalse(launcher.running)
        self.assertIn("COM5", launcher.last_error)
        self.assertIn("独占", launcher.last_error)
        self.assertTrue(any("PermissionError" in x for x in launcher.logs(30)))

    def test_start_still_true_for_live_child(self) -> None:
        launcher = HostLauncher()
        settings = {"host": {"use_lan": True, "player_name": "POKELDN", "auto_start": True}, "pad": {}}
        proc = _AliveProc()
        with patch.object(HostLauncher, "check_boards", return_value={"ok": True, "error": "", "warn": ""}), \
                patch("core.launcher.subprocess.Popen", return_value=proc), \
                patch("core.launcher.time.monotonic", side_effect=[0.0, 2.0]):
            ok = launcher.start(381, "479DFFB2738C1B9B", settings)
        self.assertTrue(ok)
        self.assertTrue(launcher.running)
        self.assertEqual(launcher.last_error, "")

    def test_status_exposes_normal_exit_code_for_room_timeout_diagnosis(self) -> None:
        """正常等待控制台超时的退出码 0 要能被引擎区分，不能误报成串口/板子异常。"""
        class _ZeroExitProc:
            pid = 424244
            stdout = iter(())

            def poll(self):
                return 0

            def wait(self, timeout=None):
                return 0

        launcher = HostLauncher()
        launcher._proc = _ZeroExitProc()
        launcher._read()
        self.assertEqual(launcher.last_exit_code, 0)
        self.assertEqual(launcher.status()["exit_code"], 0)
        self.assertTrue(any("返回码 0" in line for line in launcher.logs(10)))


if __name__ == "__main__":
    unittest.main()
