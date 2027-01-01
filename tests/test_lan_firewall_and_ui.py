# -*- coding: utf-8 -*-
"""v0.4.15-v14：局域网开房按需授权、真实连接阶段、Switch 组合键与界面契约。"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import lan_firewall as firewall_mod  # noqa: E402
from core.launcher import HostLauncher  # noqa: E402
from core.pad import build_report  # noqa: E402
import app as app_mod  # noqa: E402

_IS_WIN = os.name == "nt"
_PROGRAM = r"C:\Tools\MaxLair\runtime\python.exe"
_BLOCKED = {"blocks": ["Python", "Python"], "our_rule": False, "other_allow": False}
_ALLOWED = {"blocks": [], "our_rule": True, "other_allow": False}


@unittest.skipUnless(_IS_WIN, "Windows 防火墙测试")
class LanFirewallTests(unittest.TestCase):
    def test_probe_reads_blocks_and_existing_allow_without_modifying(self):
        with patch.object(firewall_mod, "_run_ps", return_value=json.dumps(_BLOCKED)) as ps:
            r = firewall_mod.probe(_PROGRAM)
        self.assertTrue(r["ok"])
        self.assertFalse(r["ready"])
        self.assertEqual(r["blocks"], ["Python", "Python"])
        script = ps.call_args[0][0]
        self.assertIn("HNetCfg.FwPolicy2", script)
        self.assertNotIn("$fw.Rules.Add", script)
        self.assertNotIn("$r.Enabled=", script)

        with patch.object(firewall_mod, "_run_ps", return_value=json.dumps(_ALLOWED)):
            r = firewall_mod.probe(_PROGRAM)
        self.assertTrue(r["ready"])

        with patch.object(firewall_mod, "_run_ps",
                          return_value=json.dumps({"blocks": [], "our_rule": False,
                                                   "other_allow": True})):
            r = firewall_mod.probe(_PROGRAM)
        self.assertTrue(r["ready"], "已有的有效 UDP 放行规则不应再要求管理员授权")

    def test_probe_surfaces_powershell_error(self):
        with patch.object(firewall_mod, "_run_ps", return_value="ERR:拒绝访问"):
            r = firewall_mod.probe(_PROGRAM)
        self.assertFalse(r["ok"])
        self.assertFalse(r["ready"])
        self.assertIn("拒绝访问", r["error"])

    def test_ensure_does_not_ask_admin_when_already_allowed(self):
        with tempfile.TemporaryDirectory() as td, \
                patch.object(firewall_mod, "probe", return_value={"ok": True, "ready": True,
                                                                  "blocks": []}), \
                patch.object(firewall_mod, "_is_admin", side_effect=AssertionError("不该探测管理员")), \
                patch.object(firewall_mod, "_run_apply_elevated", side_effect=AssertionError("不该弹 UAC")), \
                patch.object(firewall_mod, "_run_apply_direct", side_effect=AssertionError("不该运行修复")):
            r = firewall_mod.ensure(_PROGRAM, td)
        self.assertTrue(r["ok"])
        self.assertTrue(r["already"])
        self.assertFalse(r["elevated"])
        self.assertIn("无需管理员权限", r["message"])

    def test_ensure_uses_direct_apply_when_already_admin(self):
        with tempfile.TemporaryDirectory() as td, \
                patch.object(firewall_mod, "probe", side_effect=[
                    {"ok": True, "ready": False, "blocks": ["Python"]},
                    {"ok": True, "ready": True, "blocks": []},
                ]), \
                patch.object(firewall_mod, "_is_admin", return_value=True), \
                patch.object(firewall_mod, "_run_apply_direct",
                             return_value={"ok": True, "disabled": 2}) as direct, \
                patch.object(firewall_mod, "_run_apply_elevated", side_effect=AssertionError("不该弹 UAC")):
            r = firewall_mod.ensure(_PROGRAM, td)
        self.assertTrue(r["ok"])
        self.assertTrue(r["ready"])
        self.assertFalse(r["elevated"])
        direct.assert_called_once()
        self.assertEqual(r["disabled_rules"], 2)

    def test_ensure_requests_uac_only_when_needed(self):
        with tempfile.TemporaryDirectory() as td, \
                patch.object(firewall_mod, "probe", side_effect=[
                    {"ok": True, "ready": False, "blocks": ["Python"]},
                    {"ok": True, "ready": True, "blocks": []},
                ]), \
                patch.object(firewall_mod, "_is_admin", return_value=False), \
                patch.object(firewall_mod, "_run_apply_direct", side_effect=AssertionError("不该直接改")), \
                patch.object(firewall_mod, "_run_apply_elevated",
                             return_value={"ok": True, "disabled": 2}) as elevated:
            r = firewall_mod.ensure(_PROGRAM, td)
            ps1, result_file = elevated.call_args[0]
            self.assertTrue(Path(ps1).is_file())
            self.assertEqual(Path(ps1).name, "lan_firewall_ensure.ps1")
            self.assertEqual(Path(result_file).name, "lan_firewall_result.json")
        self.assertTrue(r["ok"])
        self.assertTrue(r["elevated"])
        elevated.assert_called_once()

    def test_ensure_reports_cancelled_uac_with_retry_hint(self):
        with tempfile.TemporaryDirectory() as td, \
                patch.object(firewall_mod, "probe",
                             return_value={"ok": True, "ready": False, "blocks": ["Python"]}), \
                patch.object(firewall_mod, "_is_admin", return_value=False), \
                patch.object(firewall_mod, "_run_apply_elevated",
                             return_value={"ok": False, "cancelled": True,
                                           "error": "管理员授权已取消"}):
            r = firewall_mod.ensure(_PROGRAM, td)
        self.assertFalse(r["ok"])
        self.assertTrue(r["cancelled"])
        self.assertIn("重试", r["error"])

    def test_scripts_only_touch_this_program_and_keep_remote_scope_local(self):
        probe = firewall_mod.probe_script(_PROGRAM)
        apply = firewall_mod.apply_script(_PROGRAM, r"C:\Logs\lan_firewall_result.json")
        self.assertIn(firewall_mod.rule_name(_PROGRAM), probe)
        self.assertIn(firewall_mod.rule_name(_PROGRAM), apply)
        self.assertNotEqual(firewall_mod.rule_name(_PROGRAM),
                            firewall_mod.rule_name(r"C:\Tools\Other\runtime\python.exe"),
                            "不同安装路径不能共用同一个防火墙规则名")
        for token in ("$r.ApplicationName -ine $program", "Test-LanUdpPorts",
                      "30000,40000,49152,49153,49154,49155", "CurrentProfileTypes"):
            self.assertIn(token, probe)
        for token in ("$r.ApplicationName -ine $program", "$r.Enabled=$false",
                      "$fw.Rules.Remove($ruleName)", "$rule.LocalPorts='30000,40000,49152-49155'",
                      "$rule.RemoteAddresses='LocalSubnet'", "$rule.Protocol=17",
                      "$rule.Profiles=7", "复核失败", "$blockProto -eq 17 -or $blockProto -eq 256"):
            self.assertIn(token, apply)
        # 阻止规则只能停用；不能按名字删除其它程序，也不能改整机防火墙配置。
        self.assertNotIn("$fw.Rules.Remove($r.Name)", apply)
        self.assertNotIn("Remove-NetFirewallRule", apply)
        self.assertNotIn("Set-NetFirewallProfile", apply)

    @unittest.skipUnless(_IS_WIN, "PowerShell 语法检查")
    def test_generated_powershell_parses_without_running(self):
        with tempfile.TemporaryDirectory() as td:
            for name, script in (
                ("probe", firewall_mod.probe_script(_PROGRAM)),
                ("apply", firewall_mod.apply_script(_PROGRAM, str(Path(td) / "result.json"))),
            ):
                p = Path(td) / f"{name}.ps1"
                p.write_text(script, encoding="utf-8-sig")
                cmd = ("$t=$null;$e=$null;"
                       "[System.Management.Automation.Language.Parser]::ParseFile('"
                       + str(p).replace("'", "''") + "',[ref]$t,[ref]$e) | Out-Null;"
                       "if($e){$e | ForEach-Object { $_.Message }; exit 1} else { 'PARSE_OK' }")
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
                    capture_output=True, text=True, timeout=30,
                    encoding="utf-8", errors="replace",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                self.assertEqual(proc.returncode, 0,
                                 f"{name} 脚本语法错误：{proc.stdout}\n{proc.stderr}")


@unittest.skipUnless(_IS_WIN, "Windows API 入口测试")
class LanFirewallApiTests(unittest.TestCase):
    def _api(self):
        api = app_mod.Api.__new__(app_mod.Api)
        api.settings = {"pokeldn": {"python": _PROGRAM}, "host": {}}
        api._lan_fw_lock = threading.Lock()
        api.logs = []
        api.log = lambda *a, **k: api.logs.append(a)
        return api

    def test_ensure_uses_the_same_python_as_the_host_process(self):
        api = self._api()
        with tempfile.TemporaryDirectory() as td, \
                patch.object(app_mod.paths, "logs_dir", return_value=Path(td)), \
                patch.object(app_mod.lan_firewall_mod, "ensure",
                             return_value={"ok": True, "already": True, "disabled_rules": 0}) as ensure:
            out = api.lan_firewall_ensure()
        self.assertTrue(out["ok"])
        ensure.assert_called_once_with(_PROGRAM, Path(td))

    def test_probe_is_read_only_and_does_not_prompt(self):
        api = self._api()
        with patch.object(app_mod.lan_firewall_mod, "probe",
                          return_value={"ok": True, "ready": False,
                                        "blocks": ["Python"]}) as probe, \
                patch.object(app_mod.lan_firewall_mod, "ensure",
                             side_effect=AssertionError("探测绝不能申请管理员权限")):
            out = api.lan_firewall_probe()
        self.assertFalse(out["ready"])
        probe.assert_called_once_with(_PROGRAM)

    def test_app_has_one_authorization_entrypoint_and_state_exposes_mode(self):
        text = (ROOT / "app.py").read_bytes().decode("utf-8-sig")
        self.assertEqual(text.count("lan_firewall_mod.ensure("), 1)
        # 两处只读探测：独立权限检查 + 连接诊断；都不能申请管理员权限。
        self.assertEqual(text.count("lan_firewall_mod.probe("), 2)
        self.assertIn('host["use_lan"] = bool((self.settings.get("host") or {}).get("use_lan"))',
                      text)
        # 开房日志也使用统一的用户文案。
        self.assertIn('mode_txt = "本地局域网开房" if', text)
        self.assertIn('else "板子开房"', text)


class HostModeSyncTests(unittest.TestCase):
    def _launcher(self) -> HostLauncher:
        h = HostLauncher()
        h._proc = SimpleNamespace(pid=123, poll=lambda: None)
        return h

    def test_lan_stage_never_claims_connected_before_switch_broadcast_and_join(self):
        h = self._launcher()
        h.started_lan = True
        h._log("[lan] this computer has 192.0.2.187, 172.30.227.8; waiting for the console's first browse")
        st = h.status()
        self.assertTrue(st["process_use_lan"])
        self.assertEqual(st["lan_stage"], "waiting_browse")
        self.assertFalse(st["lan_broadcast_seen"])
        self.assertFalse(st["lan_connected"], "进程在等广播不能算 Switch 已连接")

        h._log("[lan] a browse from 192.0.2.50: hosting on 192.0.2.187")
        st = h.status()
        self.assertEqual(st["lan_stage"], "browse_seen")
        self.assertTrue(st["lan_broadcast_seen"])
        self.assertFalse(st["lan_connected"])

        h._log("[lan] keyed by the first browse, session key 00")
        st = h.status()
        self.assertEqual(st["lan_stage"], "keyed")
        self.assertTrue(st["lan_broadcast_seen"])
        self.assertFalse(st["lan_connected"])

        h._log("[sw] 192.0.2.50 seated at LDN node 1 ('tester')")
        st = h.status()
        self.assertEqual(st["lan_stage"], "joined")
        self.assertTrue(st["lan_connected"])

        h._log("[sw] the adventure has started; handing the session to the console")
        self.assertEqual(h.status()["lan_stage"], "started")
        self.assertTrue(h.status()["lan_connected"])

        h._log("[sw] no console browsed on any of this computer's networks")
        st = h.status()
        self.assertEqual(st["lan_stage"], "no_browse")
        self.assertFalse(st["lan_broadcast_seen"])
        self.assertFalse(st["lan_connected"])

    def test_host_current_trip_rejects_room_started_with_old_mode(self):
        api = app_mod.Api.__new__(app_mod.Api)
        api.settings = {"host": {"use_lan": True}}
        api.host = SimpleNamespace(running=True, started_at=1.0, started_lan=False)
        api.engine = SimpleNamespace(session_trips=0, trip_started=0.0)
        api._host_run_floor = 0.0
        self.assertFalse(api._host_current_for_trip(), "切到局域网后不能复用旧板子房间")
        api.host.started_lan = True
        self.assertTrue(api._host_current_for_trip())

    def test_host_prestart_restarts_only_when_mode_changed(self):
        class FakeHost:
            def __init__(self, lan: bool):
                self.running = True
                self.started_lan = lan
                self.started_at = 1.0
                self.stop_calls = 0

            def stop(self):
                self.stop_calls += 1
                self.running = False

        def make(lan: bool):
            api = app_mod.Api.__new__(app_mod.Api)
            api.settings = {"host": {"use_lan": True}}
            api.host = FakeHost(lan)
            api._host_lock = threading.Lock()
            api.log = lambda *a, **k: None
            api.host_start = Mock(return_value={"ok": True})
            return api

        with patch.object(app_mod.time, "sleep", return_value=None):
            api = make(False)
            api._host_prestart("pid")
            self.assertEqual(api.host.stop_calls, 1)
            api.host_start.assert_called_once()

            api2 = make(True)
            api2._host_prestart("pid")
            self.assertEqual(api2.host.stop_calls, 0, "方式一致时继续复用")
            api2.host_start.assert_not_called()

    def test_lan_diagnostics_explains_waiting_for_switch_without_prompting(self):
        api = app_mod.Api.__new__(app_mod.Api)
        api.settings = {"host": {"use_lan": True}, "pokeldn": {"python": _PROGRAM}}
        api.host = SimpleNamespace(status=lambda: {
            "running": True, "pid": 123, "process_use_lan": True,
            "lan_stage": "waiting_browse", "lan_broadcast_seen": False,
            "lan_connected": False, "error": "",
        })
        api.engine = SimpleNamespace(running=True)
        with patch.object(app_mod.lan_firewall_mod, "probe",
                          return_value={"ok": True, "ready": True, "blocks": []}), \
                patch.object(app_mod.Api, "_lan_udp_listening", return_value=True), \
                patch.object(app_mod.Api, "_lan_ipv4_rows", return_value=[
                    {"interface": "以太网", "address": "192.0.2.187", "netmask": "255.255.255.0"},
                    {"interface": "vgate0", "address": "172.30.227.8", "netmask": "255.255.255.255"},
                ]), \
                patch.object(app_mod.Api, "_lan_nintendo_peers", return_value=[
                    {"ip": "192.0.2.247", "mac": "D0:55:09:00:00:22"},
                ]), \
                patch.object(app_mod.lan_firewall_mod, "ensure",
                             side_effect=AssertionError("诊断不能申请管理员权限")):
            out = api.lan_diagnostics()
        self.assertTrue(out["ok"])
        self.assertTrue(out["listening"])
        self.assertEqual(out["udp_port"], 30000)
        self.assertTrue(any("还没收到 Switch 的局域网广播" in w for w in out["warnings"]))
        self.assertTrue(any("Nintendo 设备（192.0.2.247）" in w for w in out["warnings"]))
        self.assertEqual(out["nintendo_peers"][0]["ip"], "192.0.2.247")
        self.assertTrue(any("多个 IPv4" in w for w in out["warnings"]))
        self.assertIn("同时按 L + R", "；".join(out["switch_steps"]))

    def test_lan_diagnostics_flags_old_board_room_after_mode_switch(self):
        api = app_mod.Api.__new__(app_mod.Api)
        api.settings = {"host": {"use_lan": True}, "pokeldn": {"python": _PROGRAM}}
        api.host = SimpleNamespace(status=lambda: {
            "running": True, "pid": 123, "process_use_lan": False,
            "lan_stage": "", "lan_broadcast_seen": False,
            "lan_connected": False, "error": "",
        })
        with patch.object(app_mod.lan_firewall_mod, "probe",
                          return_value={"ok": True, "ready": True, "blocks": []}), \
                patch.object(app_mod.Api, "_lan_udp_listening", return_value=True), \
                patch.object(app_mod.Api, "_lan_ipv4_rows", return_value=[
                    {"interface": "以太网", "address": "192.0.2.187", "netmask": "255.255.255.0"},
                ]), \
                patch.object(app_mod.Api, "_lan_nintendo_peers", return_value=[]):
            out = api.lan_diagnostics()
        self.assertTrue(out["host"]["mode_mismatch"])
        self.assertFalse(out["host_process_use_lan"])
        self.assertTrue(any("板子方式的旧房间" in w for w in out["warnings"]))

    def test_nintendo_peer_parsing_reads_arp_without_modifying_network(self):
        out = SimpleNamespace(stdout=(
            "  192.0.2.1 a4-ba-70-d8-5d-bc dynamic\n"
            "  192.0.2.247 d0-55-09-00-00-22 dynamic\n"
            "  192.0.2.75 f6-fe-40-aa-b4-20 dynamic\n"
        ))
        with patch.object(app_mod.subprocess, "run", return_value=out) as run:
            rows = app_mod.Api._lan_nintendo_peers()
        self.assertEqual(rows, [{"ip": "192.0.2.247", "mac": "D0:55:09:00:00:22"}])
        self.assertEqual(run.call_args.args[0], ["arp", "-a"])

    def test_lan_combo_is_one_report_with_L_R_and_left_stick(self):
        report = bytes.fromhex(build_report(["L", "R", "LSTICK"]))
        mask = int.from_bytes(report[:2], "little")
        self.assertEqual(mask, 0x0430, "L+R+左摇杆必须同一次报告按下")

    def test_pad_tap_api_accepts_the_lan_mode_combo(self):
        api = app_mod.Api.__new__(app_mod.Api)
        api.pad = Mock()
        api.log = lambda *a, **k: None
        out = api.pad_tap(["L", "R", "LSTICK"], 280)
        self.assertTrue(out["ok"])
        api.pad.tap.assert_called_once_with(["L", "R", "LSTICK"], 280)


class HostModeUiContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        cls.js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
        cls.css = (ROOT / "ui" / "style.css").read_text(encoding="utf-8")

    def test_top_status_dropdown_offers_both_host_modes(self):
        start = self.html.index('id="sbar"')
        end = self.html.index('id="chipState"', start)
        sbar = self.html[start:end]
        self.assertIn('id="hostModeTop"', sbar)
        seg_start = sbar.index('id="hostModeTop"')
        seg_end = sbar.index("</span>", seg_start)
        seg = sbar[seg_start:seg_end]
        self.assertIn('data-v="lan"', seg)
        self.assertIn('data-v="radio"', seg)
        self.assertIn("本地局域网开房", seg)
        self.assertIn("板子开房", seg)
        self.assertIn('id="topHostModeNote"', sbar)

    def test_switching_has_no_confirm_and_shows_exact_feedback(self):
        self.assertIn('已切换至本地局域网', self.js)
        self.assertIn('已切换至板子', self.js)
        start = self.js.index("async function switchHostMode(")
        end = self.js.index("function renderChrome(", start)
        fn = self.js[start:end]
        self.assertNotIn("askConfirm", fn, "切换开房方式不能弹二次确认")
        self.assertIn("S.hostModeFeedback = useLan ?", fn)
        self.assertIn("toast(S.hostModeFeedback)", fn)
        self.assertIn('if (savedOk && useLan && !(S.hostAuth && S.hostAuth.state === "ok")) {', fn)
        self.assertIn("await ensureLanAuthorization(true);", fn)

    def test_only_explicit_lan_switch_requests_admin_authorization(self):
        # 只有 ensureLanAuthorization 里这一处后端调用；启动、轮询、切板子都不调用。
        self.assertEqual(self.js.count('api("lan_firewall_ensure"'), 1)
        self.assertEqual(self.js.count('api("lan_firewall_probe"'), 1)
        self.assertEqual(self.js.count('api("lan_diagnostics"'), 1)
        self.assertIn('api("lan_firewall_ensure", [], 180000)', self.js)
        self.assertIn('api("lan_firewall_probe", [], 30000)', self.js)
        # 页面加载时只做一次只读预检，不会申请管理员权限。
        start = self.js.index("function renderChrome(")
        end = self.js.index("function renderBanner(", start)
        render = self.js[start:end]
        self.assertIn("probeLanAuthorization()", render)
        self.assertNotIn("ensureLanAuthorization", render)
        self.assertNotIn("lan_firewall_ensure", render)
        # 设置加载/表单填写不能触发授权。
        start = self.js.index("async function fillSettings(")
        end = self.js.index("function collectSettings(", start)
        fill = self.js[start:end]
        self.assertNotIn("lan_firewall_ensure", fill)
        self.assertNotIn("lan_firewall_probe", fill)
        self.assertNotIn("ensureLanAuthorization", fill)
        self.assertNotIn("probeLanAuthorization", fill)
        # 开始开房前只读已确认的权限状态，不再重新检查 / 弹 UAC。
        start = self.js.index('bind("#btnHostStart"')
        end = self.js.index('bind("#btnHostStop"', start)
        host_start = self.js[start:end]
        self.assertIn("lanAuthReady()", host_start)
        self.assertNotIn("lan_firewall", host_start)
        self.assertNotIn("ensureLanAuthorization", host_start)
        self.assertNotIn("probeLanAuthorization", host_start)
        # 「申请授权」按钮也必须由用户明确点击。
        self.assertIn('$("#btnLanPerm")', self.js)

    def test_lan_hint_explains_switch_manual_steps(self):
        self.assertIn('id="hostLanHint"', self.html)
        start = self.html.index('id="hostLanHint"')
        end = self.html.index("</div>", start)
        hint = self.html[start:end]
        for token in ("游戏「设置」界面", "<kbd>L</kbd> + <kbd>R</kbd>", "按下左摇杆",
                      "左摇杆向下按", "同一局域网", "开始搜索", "关闭 VPN", "不需要开房板和 Switch 密钥"):
            self.assertIn(token, hint)
        self.assertIn("本地局域网开房", hint)
        self.assertIn('id="hostModeSwitch"', self.html)
        self.assertIn('id="hostModeAuth"', self.html)
        # 放大后的右侧权限 / 连接状态区（用户明确要求右侧提示更醒目）。
        for ident in ("lanStatusPanel", "lanPermText", "lanLinkText", "btnLanPerm",
                      "btnLanDiag", "lanLinkNote", "lanDiagNote"):
            self.assertIn(f'id="{ident}"', self.html)

    def test_permission_is_prechecked_once_and_start_never_rechecks(self):
        self.assertIn("lanAuth: lanAuthReady(s)", self.js)
        self.assertIn("const blocked = !ready.cap || !ready.pad || !ready.plan || !ready.lanAuth;",
                      self.js)
        self.assertIn('!ready.lanAuth && "本地局域网开房权限未放行"', self.js)
        self.assertIn("正在只读检查本地局域网开房权限（不会申请管理员权限）", self.js)
        self.assertIn("lanAuthChecked", self.js)
        self.assertIn("放行后不会再重复检查或弹窗", self.js)
        # 已确认权限后，再点同一种方式直接返回，不重复探测、不重复 UAC。
        self.assertIn('S.hostAuth && S.hostAuth.state === "ok"', self.js)

    def test_waiting_for_switch_is_not_reported_as_ready(self):
        for token in ("等待 Switch 联机", "等待 Switch 广播", "上次没收到 Switch 广播",
                      "Switch 已接入", "正在连接 Switch", "方式不一致·需重开",
                      "还没收到 Switch 的局域网广播", "正在检查权限"):
            self.assertIn(token, self.js)
        self.assertIn("hostReady = !!host.lan_connected;", self.js)
        self.assertIn("hostReady = !!authOk && !lastNoBrowse && !lastHostError;", self.js)
        self.assertIn("host: hostReady,", self.js)
        self.assertIn("本地局域网开房权限未放行", self.js)
        self.assertIn("重新检查", self.js)
        self.assertIn("申请授权", self.js)

    def test_host_mode_controls_have_high_contrast_and_right_status_panel(self):
        for token in (
            "#hostModeTop b, #hostMode b{",
            "color:#1D2A3C !important;font-size:13px !important;font-weight:900 !important;",
            "background:#175EA8 !important;color:#FFFFFF !important;",
            'html[data-theme="dark"] #hostModeTop b, html[data-theme="dark"] #hostMode b{color:#DCE8F6 !important}',
            "grid-template-columns:minmax(0,1fr) minmax(260px,320px) !important;",
            ".modehint .mh-main > b{display:block;font-size:16.5px !important;",
            ".mh-value{font-size:15px !important;font-weight:900 !important;",
        ):
            self.assertIn(token, self.css)

    def test_switch_lan_mode_combo_button_and_waiting_banner(self):
        self.assertIn('id="btnLanCombo"', self.html)
        self.assertIn('id="bannerFix"', self.html)
        self.assertIn("发送 L + R + 按下左摇杆", self.html)
        self.assertIn("先在 Switch 游戏内「设置」界面", self.html)
        for token in (
            "async function lanComboAction",
            'apiOk("pad_tap", [["L", "R", "LSTICK"], 280])',
            "comboBtn.disabled = !lan || !padOk || busy;",
            "function renderBanner",
            "fix.disabled = showFix && (!!e.running || !(s.pad && s.pad.connected));",
            "还没收到 Switch 局域网广播",
            "发送 L+R+左摇杆",
            "const lanResetErr = !!(lan && e.error && String(e.error).includes(\"本地模式会被重置\"));",
            "showFix = lanResetErr;",
            'bar.classList.toggle("lanhint", showFix);',
            'bar.hidden = S.bannerClosedKey === key;',
            "S.bannerClosedKey = S.bannerKey;",
            'bannerClosedKey: "",',
        ):
            self.assertIn(token, self.js)
        self.assertIn("#btnLanCombo", self.js)
        self.assertIn("#bannerFix", self.js)
        self.assertIn(".banner.lanhint b", self.css)
        self.assertIn("#btnLanCombo{", self.css)

    def test_progress_areas_are_named_stages_one_to_four(self):
        for label in ("阶段一", "阶段二", "阶段三", "阶段四"):
            self.assertIn(label, self.html)
        for old in ("区域一", "区域二", "区域三", "区域四"):
            self.assertNotIn(old, self.html)
            self.assertNotIn(old, self.js)
        self.assertIn('<option value="1">阶段一</option>', self.html)
        self.assertIn('<option value="2">阶段二</option>', self.html)
        self.assertIn('<option value="3">阶段三</option>', self.html)
        self.assertIn('<option value="final">阶段四（结算前）</option>', self.html)
        self.assertIn('"阶段1": "阶段一"', self.js)
        self.assertIn('"阶段3": "阶段三"', self.js)

    def test_top_status_never_uses_red_and_done_is_green(self):
        for tone in ("ok", "warn", "info"):
            m = re.search(r"header\.top > #chipState\." + tone + r"\{([^}]*)\}", self.css)
            self.assertIsNotNone(m, f"缺少顶部状态 {tone} 配色")
            rule = m.group(1).lower()
            self.assertNotIn("red", rule)
            self.assertNotIn("219,68,55", rule)
            self.assertNotIn("#db4437", rule)
        self.assertIn('st.className = "schip state info statusfold"; st.querySelector("b").textContent = "无法开始";',
                      self.js)
        self.assertNotIn("schip state bad statusfold", self.js)
        self.assertIn('note.classList.toggle("done"', self.js)
        m = re.search(r"#page-run #runPctNote\.done\{([^}]*)\}", self.css)
        self.assertIsNotNone(m)
        self.assertIn("#7fe3a6", m.group(1).lower())
        # 阶段已完成仍是绿色。
        self.assertIn(".psteps i.done{background:var(--green-l)", self.css)

    def test_old_unclear_host_copy_is_removed_from_ui(self):
        ui = self.html + "\n" + self.js
        for old in ("开房板串口", "开房 CM", "开房CM", "局域网 LAN", "板子（ESP32）"):
            self.assertNotIn(old, ui)
        self.assertGreaterEqual(ui.count("本地局域网开房"), 3)
        self.assertGreaterEqual(ui.count("板子开房"), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
