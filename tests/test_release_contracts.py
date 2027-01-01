# -*- coding: utf-8 -*-
"""不启动应用，只读核对发布前最容易漏掉的版本、编码和空白模板约定。"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ReleaseContractTests(unittest.TestCase):
    def test_version_is_next_local_test_build_and_entry_keeps_bom(self):
        raw = (ROOT / "app.py").read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "app.py 必须保持 UTF-8 BOM")
        text = raw.decode("utf-8-sig")
        compile(text, "app.py", "exec")   # 安装版入口必须先能编译；v2 曾因缩进错误启动即退出
        m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, flags=re.M)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), "0.4.15")
        self.assertTrue((ROOT / "build" / "build_release.ps1").read_bytes().startswith(
            b"\xef\xbb\xbf"), "build_release.ps1 必须保持 UTF-8 BOM")

    def test_all_shipped_python_sources_compile(self):
        """启动语法错误必须在测试阶段拦截，不能等用户安装后才发现。"""
        bad = []
        for path in ROOT.rglob("*.py"):
            rel = path.relative_to(ROOT)
            if any(part in (".git", "__pycache__", "build", "release", "tests") for part in rel.parts):
                continue
            try:
                compile(path.read_bytes().decode("utf-8-sig"), str(rel), "exec")
            except Exception as exc:  # noqa: BLE001
                bad.append(f"{rel}: {exc}")
        self.assertEqual(bad, [], "随包 Python 源码存在语法错误，安装版将无法启动")

    def test_release_notes_and_public_terms_start_with_this_test_build(self):
        notes = (ROOT / "docs" / "RELEASE_NOTES.md").read_text(encoding="utf-8")
        self.assertTrue(notes.startswith("# 极巨大冒险助手 v0.4.15"))
        self.assertIn("神兽闪光", notes)
        self.assertNotIn("关底", (ROOT / "README.md").read_text(encoding="utf-8"))
        self.assertNotIn("关底", (ROOT / "AGENTS.md").read_text(encoding="utf-8"))
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("关底", html)
        self.assertIn("神兽闪光", html)

    def test_blank_profile_template_is_still_empty(self):
        data = json.loads((ROOT / "resources" / "profiles.json").read_text(encoding="utf-8"))
        self.assertEqual(data, {"version": 6, "profiles": [], "species_stats": {},
                                "species_marks": {}})

    def test_floating_window_contract_is_independent_from_regular_mini(self):
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
        css = (ROOT / "ui" / "style.css").read_text(encoding="utf-8")
        for ident in ("floatPage", "floatFlow", "floatPct", "floatTrips", "floatTime",
                      "floatPin", "floatRun", "floatStop", "floatExit", "floatMon", "floatMonSep",
                      "miniMenuClassic", "miniMenuFloat"):
            self.assertIn(f'id="{ident}"', html)
        self.assertNotIn("floatGrip", html)
        # 悬浮窗是独立页面/样式/状态机，不动常规小窗的 id 与 setMini 入口。
        for token in ("function enterFloatMode", "function renderFloat", "dataset.float",
                      "setFloatText", "float_topmost",
                      "空闲，等待开始", "float_drag_begin", "float_drag_move",
                      "float_drag_end", "setPointerCapture", "function floatPointerDown",
                      "function startFloatDrag", "FLOAT_LONG_PRESS_MS = 300",
                      "FLOAT_LONG_PRESS_SLOP = 14", 'ev.target.closest("button")'):
            self.assertIn(token, js)
        self.assertNotIn("float_configure", js)
        for token in ("float_drag_begin", "float_drag_move", "float_drag_end"):
            self.assertIn(token, (ROOT / "app.py").read_bytes().decode("utf-8-sig"))
        self.assertNotIn("float_configure", (ROOT / "app.py").read_bytes().decode("utf-8-sig"))
        self.assertIn("html[data-float=\"1\"]", css)
        self.assertIn(".floatpage[data-state=\"alert\"]", css)
        self.assertIn("html[data-float=\"1\"] body{background:#000!important", css)
        self.assertIn("html[data-float=\"1\"][data-float-alpha=\"1\"] body{background:transparent!important}", css)
        self.assertIn("html[data-float=\"1\"][data-float-alpha=\"1\"] #floatPage{background:transparent}", css)
        self.assertIn('dataset.floatAlpha = r && r.alpha ? "1" : "0"', js)
        self.assertIn("border-radius:32px;background-color:#000;box-shadow:none", css)
        self.assertIn("background-color:#f3cbc6", css)
        self.assertNotIn("inset 0 0 0 1px rgba(255,255,255,.065)", css)
        self.assertIn("backdrop-filter:blur(1.4px)", css)
        self.assertIn(".floatpage.expanded.armed .float-panel{pointer-events:auto}", css)
        self.assertIn('page.addEventListener("pointermove", floatPointerMove)', js)
        self.assertIn('page.addEventListener("pointerdown", floatPointerDown)', js)
        self.assertIn('page.addEventListener("pointerup", floatPointerUp)', js)
        self.assertIn('classList.remove("armed")', js)
        # 三项数值固定槽位与宝可梦名称：内容不挤压相邻列，名称空间不足时省略号截断。
        self.assertIn("flex:0 0 44px;width:44px", css)
        self.assertIn(".float-trips{flex:0 0 48px;width:48px;text-align:center}", css)
        self.assertIn(".float-time{flex:0 0 34px;width:34px", css)
        self.assertIn("display:flex;align-items:center;gap:7px;height:21px", css)
        self.assertIn("text-align:center;font-size:15.5px;line-height:21px;font-weight:780", css)
        self.assertIn(".float-meta{font-size:10.5px;line-height:21px;font-weight:560", css)
        self.assertIn("display:inline-flex;align-items:center;justify-content:center;min-width:0;white-space:nowrap", css)
        self.assertIn(".float-cell.digit{width:1ch}", css)
        self.assertIn("color:#8a8d96", css)
        self.assertIn("color:#d7d8dc", css)
        self.assertIn("max-width:96px", css)
        self.assertIn("text-overflow:ellipsis", css)
        self.assertIn("function fmtFloatDuration", js)
        self.assertIn("function floatProfileName", js)
        self.assertIn("function floatDisplayName", js)
        self.assertIn("setFloatTimeText", js)
        # v12 数字改为字符格：只有发生变化的那一格启动明暗过渡，未变化的数字和冒号保持静止。
        self.assertIn("function _setFloatCellText", js)
        self.assertIn("function setFloatCells", js)
        self.assertIn("function setFloatPercentText", js)
        self.assertIn("function setFloatTripsText", js)
        self.assertIn("if (span.textContent === text) return false;", js)
        self.assertIn("setFloatPercentText(document.getElementById(\"floatPct\"), pct)", js)
        self.assertIn("setFloatTripsText(document.getElementById(\"floatTrips\"), tripNo)", js)
        self.assertIn("{ dip: 0.34, outDuration: 96, duration: 260, value: text }", js)
        # v12 运行数据：流程文字为空也持续刷新实时值，不再把 preparing 的进度强行显示为 0。
        self.assertNotIn('String(e.timing_state || "") === "preparing"', js)
        self.assertIn("flow: flow || ((S.floatCache || {}).flow) || floatFlowFallback(e)", js)
        self.assertIn("pct: floatPercent(e),", js)
        self.assertIn("elapsed: Math.max(0, Number(e.elapsed || 0)),", js)
        self.assertIn("setFloatText(document.getElementById(\"floatFlow\"), flow, 300, { move: 1 })", js)
        self.assertIn("const dip = Number.isFinite(opts.dip)", js)
        self.assertIn("el._floatAnimToken", js)
        self.assertIn("opacity: dip, transform: `translate3d(0,${move}px,0)`", js)
        # v10/v11 单节点先淡出、低透明时换字、再缓入；文本与名称继续使用，不再使用叠层 fx-layer。
        self.assertNotIn("fx-layer", js)
        self.assertNotIn("fx-layer", css)
        self.assertIn('id="floatTime">00:00</span>', html)
        self.assertIn("return `${String(minutes).padStart(2, \"0\")}:${String(total % 60).padStart(2, \"0\")}`;", js)
        # v13 运行灯呼吸只在 run 状态；暂停/告警不呼吸，减弱动态时不播放。
        self.assertIn("animation:floatLampBreath 2.8s steps(8,end) infinite;will-change:transform,opacity", css)
        self.assertIn("@keyframes floatLampBreath{", css)
        self.assertIn('@media (prefers-reduced-motion:reduce){.floatpage[data-state="run"] .float-lamp{animation:none}}', css)
        # 未启动显示“开始”；运行后是「结束停止」（安全收尾），不再有暂停/继续切换。
        self.assertIn("const want = running ? (finishing ? \"收尾中\" : \"结束停止\") : \"开始\"", js)
        self.assertIn("run.disabled = running ? finishing : (alert || !canStart)", js)
        self.assertIn("if (!e.running && S.floatAlert) return;", js)
        run_start = html.index('id="floatRun"')
        self.assertIn("<span>开始</span>", html[run_start:html.index('id="floatStop"', run_start)])
        self.assertIn(".float-btn>span", css)
        self.assertIn(".float-btn:hover>svg,.float-btn:focus-visible>svg{opacity:0}", css)
        self.assertIn("opacity:0;pointer-events:none", css)
        self.assertNotIn("float-grip", css)
        self.assertNotIn("floatGrip", js)
        self.assertNotIn("bindDragTarget", js)
        # 灵动岛式内部微动效：按钮弹性缩放与交错出现，雾层缓出，不改变原生窗口尺寸。
        float_layer = css[css.index("/* 灵动岛式悬停"):css.index("/* 挂机按钮悬停选择菜单")]
        self.assertIn("var(--float-spring)", float_layer)
        self.assertIn("transform:translate3d(0,3px,0) scale(.80)", float_layer)
        self.assertIn("position:absolute;inset:0;z-index:2", float_layer)
        self.assertIn(".floatpage.dragging .float-panel{opacity:0", float_layer)
        # v11 放慢整体节奏：退场更缓、更克制，保留反向错峰且延长可见时间。
        self.assertIn("transition:opacity .38s var(--float-ease) .1s,visibility 0s linear .72s", float_layer)
        self.assertIn("--float-out-delay:60ms", float_layer)
        self.assertIn("transform .56s var(--float-spring) var(--float-out-delay,0ms)", float_layer)
        self.assertIn("--float-spring:ease-out", css)
        self.assertIn("padding:13px 12px 9px 22px", css)
        self.assertIn("transition:background-color .6s var(--float-ease),color .42s var(--float-ease)", css)
        # 统一深色中性：去掉置顶绿色、停止红色等装饰性彩色，图标全部是中性线稿。
        for colored in ("#8ef0ae", "#ffb4aa", ".float-btn.danger"):
            self.assertNotIn(colored, css)
        # 新圆钉只用于悬浮窗，常规小窗原有图标保持完全不变。
        mp_pin = html[html.index('id="mpPin"'):html.index('id="mpVtoggle"')]
        self.assertIn("M9.5 2.2 13.8 6.5", mp_pin)
        float_start = html.index('id="floatPage"')
        float_block = html[float_start:html.index('id="miniMenu"', float_start)]
        self.assertIn('<circle cx="8" cy="5.45" r="3.25"/>', float_block)
        # 原生控制器完全不含展开尺寸或 configure 接口，只设置一次固定胶囊尺寸。
        fw = (ROOT / "core" / "floating_window.py").read_text(encoding="utf-8")
        self.assertNotIn("SendMessage", fw)
        self.assertNotIn("HOVER_DURATION", fw)
        self.assertNotIn("def configure", fw)
        self.assertNotIn("EXPANDED_", fw)
        self.assertIn("def drag_target", fw)
        self.assertIn("int(radius)) * 2", fw)
        self.assertIn("DARK_COLORREF = 0x00000000", fw)
        self.assertNotIn("DwmSetWindowAttribute(h, 34", fw)
        self.assertNotIn("DwmSetWindowAttribute(h, 33", fw)
        # v8 的根因修复：悬浮时关闭 pywebview 的 DWM 扩展玻璃外框，退出恢复。
        self.assertIn("def _set_region", fw)
        self.assertIn("def _set_shadow_frame", fw)
        self.assertIn("DwmExtendFrameIntoClientArea", fw)
        self.assertIn("self._set_shadow_frame(False)", fw)
        self.assertIn("self._set_shadow_frame(True)", fw)
        # v9 在外框关闭之后启用逐像素 Alpha，让浏览器 CSS 圆角真正抗锯齿。
        self.assertIn("class _DwmBlurBehind", fw)
        self.assertIn("def _set_alpha_surface", fw)
        self.assertIn("DwmEnableBlurBehindWindow", fw)
        self.assertIn("self._set_shadow_frame(False)", fw)
        order = fw.index("self._set_shadow_frame(False)")
        self.assertLess(order, fw.index("self._set_alpha_surface(True)"))
        app_text = (ROOT / "app.py").read_bytes().decode("utf-8-sig")
        self.assertIn("def _float_surface", app_text)
        self.assertIn("native.webview.DefaultBackgroundColor = Color.FromArgb(0, 0, 0, 0)", app_text)
        self.assertIn("alpha_surface=surface_ok", app_text)
        for removed in ("transparent=True", "Color.Transparent"):
            self.assertNotIn(removed, app_text)
        # v12 启动即计时、粗进度随启动增长；显示进度单调不回跳。
        engine_text = (ROOT / "core" / "engine.py").read_text(encoding="utf-8")
        self.assertIn("def _display_progress_pct", engine_text)
        self.assertIn("max(prev, raw)", engine_text)
        self.assertIn("_progress_floor = 0.0", engine_text)
        self.assertIn("不能在这里回 0", engine_text)
        self.assertIn("def _reset_ui_progress_at", engine_text)
        self.assertIn('self.state = f"{self._stage_name(1)}·准备中"', engine_text)
        self.assertIn('self.phase = "准备"', engine_text)
        self.assertIn("self._reset_ui_progress_at(ui_started)", engine_text)
        self.assertIn("if not getattr(self, \"_ui_clock_started_at\", 0.0):", engine_text)
        self.assertNotIn("if self._timing_finished and self._timing_finished_at:", engine_text)
        self.assertNotIn('if (!e.timing_done && /结算|收尾/.test(String(e.phase || ""))) pct = Math.max(pct, 96);', js)
        # v13 提示文字：仅状态显示变化，关键控制调用/等待保持原样。
        for token in [
            '·等待后续：选招 / 应援 / 捕获"',
            '·捕获中"',
            '·按照要求替换宝可梦中"',
            'if "等待后续" in s:', 'if "捕获中" in s:', 'if "按照要求替换宝可梦" in s:',
        ]:
            self.assertIn(token, engine_text)
        # 阶段1/2/3/最终段贯穿所有提示；切换模式先落幕再改原生几何；菜单提示长按拖动。
        self.assertIn('return f"{self._stage_name(index, final)}·等待选择技能"', engine_text)
        self.assertIn("battle_index=index", engine_text)
        self.assertIn('<em>极简两行 · 长按拖动</em>', html)
        self.assertNotIn('极简两行 · 悬停展开操作', html)
        self.assertIn('id="modeVeil"', html)
        self.assertIn("html[data-float=\"1\"] body > :not(#floatPage):not(#modeVeil){display:none!important}", css)
        self.assertIn("transition:opacity .38s cubic-bezier(.22,.61,.36,1)", css)
        for token in ("async function modeVeilIn", "async function modeVeilOut", "function nextModePaint",
                      "async function enterFloatMode", "async function leaveFloatMode",
                      'S._modeSwitching = "to-float"', 'S._modeSwitching = "to-full"',
                      "await modeVeilIn();", "await modeVeilOut();", "await nextModePaint();"):
            self.assertIn(token, js)
        self.assertEqual(js.count("await modeVeilIn();"), 2)
        self.assertEqual(js.count("await modeVeilOut();"), 3)
        # v0.4.13-v2：所有运行控制改为「结束停止」；阶段提示统一前缀；两类安全识别误判加防线。
        for token in ("def request_finish", "self._finish_requested = True",
                      "【结束停止】已请求：完成当前这一趟", "【结束停止】当前趟已结算并回到洞口"):
            self.assertIn(token, engine_text)
        self.assertIn("def engine_finish(self)", app_text)
        self.assertIn('apiOk("engine_finish")', js)
        self.assertIn('btn.textContent = finishing ? "结束停止中…" : "结束停止"', js)
        self.assertIn('second.textContent = "立即停止"', js)
        self.assertIn('run.textContent = on ? (finishing ? "结束停止中…" : "结束停止") : "开始"', js)
        self.assertIn('<em>极简两行 · 长按拖动</em>', html)
        self.assertNotIn("engine_pause", js)
        self.assertNotIn("engine_resume", js)
        self.assertIn("const STAGE_NAME = [\"阶段1\", \"阶段2\", \"阶段3\"]", js)
        self.assertIn("m = s.match(/^(阶段\\s*\\d+|最终段)(?:·(.+))?$/)", js)
        self.assertIn('self.state = f"{stage_prefix}·捕获中"', engine_text)
        self.assertIn('self.state = f"{stage_prefix}·按照要求替换宝可梦中"', engine_text)
        # 最终结算按真实固定行心；进洞匹配状态既要有右下白色按钮，又要跨帧确认。
        self.assertIn("first = 412", engine_text)
        self.assertIn("centers = [first + i * 105 for i in range(n)]", engine_text)
        self.assertIn("means[best] < 95", engine_text)
        self.assertIn("def _confirm_match_screen", engine_text)
        self.assertIn("tm = self._hit((\"一起挑战\", \"准备就绪\"))[0] if panel else \"\"", engine_text)
        self.assertIn("self._confirm_match_screen(waiting=False)", engine_text)
        self.assertIn("return first if self._match_screen_state(waiting=waiting) == first else \"\"", engine_text)
        self.assertNotIn("按默认第 1 项处理", engine_text)
        self.assertIn("匹配菜单高亮无法确认", engine_text)
        # v0.4.13-v3：完整查闪确认神兽未闪后，多只光标失败强制退出重进继续刷；
        # 闪光/安全锁/未完整确认仍只能停手。
        for token in ("def _cursor_restart_allowed", "def _cursor_leave_failed",
                      "self._settle_cursor_retry = True", "self._shiny_check_clear = True",
                      "self._shiny_check_clear = False",
                      "if self._recover_game(force=True):",
                      'if getattr(self, "_settle_cursor_retry", False):',
                      "神兽已完整检查并确认未闪 → 不补按 B／A，退出游戏重新进入后继续刷",
                      "神兽已确认未闪，只是结算光标无法移动/确认 → 退出游戏、重新进入，继续刷"):
            self.assertIn(token, engine_text)
        self.assertIn("self._cursor_restart_allowed(n, boss_idx)", engine_text)
        self.assertIn("self._shiny_check_clear = True", engine_text)
        # v0.4.13-v4：进匹配最后一下 A 的残影不抢按；选择挑战后等待/转场只观察。
        for token in ("menu_since: float | None = None", "if self._now() - menu_since < 1.6:",
                      "看到「大家一起挑战」菜单 → 先等画面稳定，不抢按 A",
                      "对话框「正在等待连接」→ 匹配等待中，只观察、绝不按 A",
                      "已选「大家一起挑战」→ 等待匹配/房间中，只观察，不按任何键"):
            self.assertIn(token, engine_text)
        self.assertIn("if tried_join:\n                unknown += 1", engine_text)
        self.assertIn("waiting_seen = False", engine_text)
        # 状态气泡只展示小窗原有状态，不再在尾部追加 next_hint 造成重复。
        bubble = js[js.index("function renderRunBubble(s)"):js.index("const runBubbleEl", js.index("function renderRunBubble(s)"))]
        self.assertIn('eng.state || "…"', bubble)
        self.assertNotIn("next_hint", bubble)
        self.assertIn('self.state = f"{self._stage_name(index, final)}·等待后续：选招 / 应援 / 捕获"', engine_text)
        self.assertNotIn("选招-应援-捕获", engine_text)
        # 选招：等够长稳定窗口、按真实位置闭环纠正；只认技能条最左侧凸出的 > 形游标。
        for token in ("quiet_ms=900, query_timeout=3.2", "quiet_ms: int = 600",
                      "_MOVE_CURSOR_X = (0.642, 0.695)",
                      "cv2.connectedComponentsWithStats(core, 8)",
                      "0.55 <= aspect <= 0.95 and 0.32 <= fill <= 0.68",
                      "向目标第 {target} 招微调", "def _stable_cmd_sel",
                      "指令栏高亮也要持续稳定", "默认按键时长",
                      "招式光标已稳定停在第 {target} 招"):
            self.assertIn(token, engine_text)
        self.assertNotIn("hold_ms=35", engine_text)
        self.assertNotIn("_reset_move_top", engine_text)
        self.assertNotIn("招式光标回顶", engine_text)
        # 最终神兽捕获过程保持“最终段·捕获中”；识别到结算后才切换到结算。
        self.assertIn('if seen_title:\n            self.state = "最终段·结算·等提示"', engine_text)
        self.assertNotIn('\n        self.state = "最终段·结算·等提示"\n        self.phase = "结算"\n        self.step = 4', engine_text)
        # 0.4.15 正式版：按主题累计本轮全部测试版，不保留内部测试版号和本机数据。
        notes = (ROOT / "docs" / "RELEASE_NOTES.md").read_text(encoding="utf-8")
        self.assertLess(len(notes), 10000)
        for heading in (
            "## 21 系列：自动开启 Switch 本地局域网与可取消调试",
            "## 本地局域网开房可靠性",
            "## 开房与自动恢复",
            "## 战斗、极巨化与选球",
            "## 采集、自动清理与界面体验",
            "## 升级提示",
        ):
            self.assertIn(heading, notes)
        self.assertIn("神兽闪光立即停手不再按键", notes)
        self.assertIn("对话采集双开关", notes)
        self.assertIn("0.4.15-v18", notes)
        self.assertNotIn("本地测试版", notes)
        self.assertNotIn("192.168.", notes)
        self.assertNotIn("C:\\Users", notes)
        self.assertNotIn("v0.4.11-v14", notes)
        self.assertNotIn("DWM", notes)
        # 战斗结束后的捕获提示、选路确认 3 秒后的后续预告，全部带阶段前缀。
        for token in [
            '("战斗结束-捕获" if mode == "ball" else "战斗结束-不捕获")',
            '·按照要求投球"',
            'return f"{self._stage_name(index, final)}·等待选择技能"',
            "def _planned_npc_state", "def _route_followup_state",
            "self._route_followup_at = confirmed_at + 3.0",
            "if self._now() >= self._route_followup_at:",
            "_stage_event(previous, 25, final_next=True)",
            "followup_at=getattr(self, \"_route_followup_at\", None)",
            'if "等待选择技能" in s:',
            'if "战斗结束-不捕获" in s:',
            'if "树果" in txt or "体力得到了回复" in txt:',
            'return f"{prefix}·路上事件-树果自动回复"',
        ]:
            self.assertIn(token, engine_text)
        # 明确禁止持久保存悬浮窗的位置或置顶；常规小窗原有 dsh.pinTop 不在范围内。
        low = js.lower()
        for banned in ("dsh.float", "dsh_float", "float_pos", "floating_position"):
            self.assertNotIn(banned, low)
        # 不把任何手柄操作注入新的悬浮窗面板。
        start = html.index('id="floatPage"')
        end = html.index('id="miniMenu"', start)
        block = html[start:end]
        for banned in ("mpKeys", "padTap", "蓝牙", "重启手柄", "重连手柄", "手柄"):
            self.assertNotIn(banned, block)


if __name__ == "__main__":
    unittest.main(verbosity=2)
