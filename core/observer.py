# -*- coding: utf-8 -*-
"""只读判页（观察模式）：不按键、不推进状态，只回答两个问题。

    现在在哪一页？  下一步该按什么？

手动玩的时候用：开着它自己玩，界面实时显示工具认到的页面和它认为该按的键，
对不上就说明 ROI / 关键词要调。

和 engine.py 的分工：ROI 共用 ocr.py 那一套，关键词与 engine 保持一致；
engine 管「自动跑」（按键、超时、重试），这里只管「看」——一秒一次、只读一帧，
绝不发手柄指令。故意不复用 engine 的状态机：它带着按键和等待，观察模式不能有副作用。
"""
from __future__ import annotations

from typing import Any

import cv2
import numpy as np

from . import lan_ui
from .ocr import LAIR_BOX, ROI, OcrReader

# 模板兜底：文字判不出来时，再用 .IL 标签认一次（很便宜，1~5ms/张）。
# 只在前面全部没命中时才跑，避免误判。
TEMPLATE_PAGES = {
    "闪光": ("shiny", "闪光出现", "点「＋ 记一次闪光」，再决定抓不抓"),
    "捉到": ("caught", "捉到了", "按 A 继续（进结算）"),
    "冒险失败": ("failed", "冒险失败", "按 A 退出，等回到研究员面前"),
    "失去了踪影": ("failed", "宝可梦失去了踪影", "按 A 退出，等回到研究员面前"),
    "失败画面": ("failed", "失败画面", "按 A 退出，等回到研究员面前"),
    "选路": ("route", "选路", "按 → 选路 → A"),
    "战斗": ("battle", "对战", "按 A 打开招式菜单"),
    "战斗选择": ("battle", "对战", "按 A 打开招式菜单"),
    "战斗开始": ("battle", "对战开始", "按 A 推进"),
    "现在就出发": ("door", "洞口菜单", "按 A「现在就出发」"),
}


def _result(page: str, label: str, why: str, nxt: str, **extra: Any) -> dict[str, Any]:
    return {"page": page, "label": label, "why": why, "next": nxt, **extra}


class Observer:
    def __init__(self, ocr: OcrReader, templates=None):
        self.ocr = ocr
        self.templates = templates
        # 同一页停留时画面几乎不变，缓存上次结论，省掉一整轮 OCR
        self._sig: np.ndarray | None = None
        self._out: dict[str, Any] | None = None
        self._key: tuple[int, int] = (0, 0)

    # ---------- 小工具 ----------
    def _probe(self, frame: np.ndarray, roi: str, keywords, invert: bool = False,
               auto_invert: bool = False) -> dict:
        return self.ocr.probe(frame, ROI.get(roi), keywords, invert=invert,
                              auto_invert=auto_invert)

    @staticmethod
    def _why(info: dict) -> str:
        raw = str(info.get("raw") or "").strip()
        return (f"读到「{raw[:16]}」{info.get('score', 0):.2f}"
                if raw else "这块区域没读出字")

    @staticmethod
    def _box_white(frame: np.ndarray) -> float:
        """洞口右侧白面板的近白像素占比（用于区分「列表已出」和「只是提问」）。"""
        fh, fw = frame.shape[:2]
        x, y, w, h = LAIR_BOX
        kx, ky = fw / 1920.0, fh / 1080.0
        crop = frame[int(y * ky):int((y + h) * ky), int(x * kx):int((x + w) * kx)]
        if crop.size == 0:
            return 0.0
        return float((crop.min(axis=2) > 200).mean())

    @staticmethod
    def _row_dark(frame: np.ndarray) -> float:
        """「不指定」那一行的平均亮度：黑底=光标在它上面。"""
        fh, fw = frame.shape[:2]
        x, y, w, h = ROI["target_menu"]
        kx, ky = fw / 1920.0, fh / 1080.0
        crop = frame[int(y * ky):int((y + h) * ky), int(x * kx):int((x + w) * kx)]
        return 0.0 if crop.size == 0 else float(crop.mean())

    @staticmethod
    def _profile_bits(profile: dict[str, Any] | None) -> tuple[int, int]:
        p = profile or {}
        rental = max(1, min(3, int(p.get("rental") or 1)))
        nodes = p.get("nodes") or []
        route = int((nodes[0] if nodes else {}).get("route") or 1)
        return rental, route

    @staticmethod
    def _menu_name(pos) -> str:
        try:
            return str(lan_ui.MENU_NAMES[int(pos[0])][int(pos[1])])
        except (IndexError, TypeError, ValueError):
            return "未知"

    # ---------- 主入口 ----------
    def look(self, frame: np.ndarray | None,
             profile: dict[str, Any] | None = None) -> dict[str, Any]:
        """带缓存的一帧判页：画面没变就直接返回上次结论，观察模式常驻也不卡。"""
        if frame is None or getattr(frame, "size", 0) == 0:
            self._sig = None
            return _result("none", "无画面", "采集卡没有取到帧",
                           "检查 HDMI 线 / NS 是否亮屏 / 采集卡是否被 OBS 占用")
        luma = float(frame.mean())
        if luma < 4.0:
            self._sig = None
            return _result("none", "无信号（黑屏）", f"整帧亮度 {luma:.1f}",
                           "NS 是否亮屏 / HDMI 是否插好 / 采集卡是否被 OBS 占用")
        sig = self._signature(frame)
        key = self._profile_bits(profile)
        if (self._sig is not None and self._out is not None and self._key == key
                and float(np.abs(sig - self._sig).mean()) < 2.0):
            out = dict(self._out)
            out["cached"] = True
            return out
        out = self._classify(frame, profile)
        out["cached"] = False
        self._sig, self._out, self._key = sig, dict(out), key
        return out

    @staticmethod
    def _signature(frame: np.ndarray) -> np.ndarray:
        """32×18 灰度缩略图，用来判断「画面有没有变」。"""
        return cv2.resize(frame, (32, 18), interpolation=cv2.INTER_AREA).astype(np.int16)

    def _classify(self, frame: np.ndarray,
                  profile: dict[str, Any] | None = None) -> dict[str, Any]:
        rental, route = self._profile_bits(profile)

        # 21 系列：OPTION 开启局域网 / 成功白框 / 红底主菜单光标 / 21-1 基准。
        # 这些判据只看特殊版式，命中时不必再跑普通页面 OCR；只读，不发按键。
        tpl = self.templates
        white = lan_ui.white_panel_ratio(frame)
        if tpl is not None and white >= 0.55:
            hit = tpl.match_one(frame, "成功白框21")
            if hit.hit:
                return _result(
                    "lan_success", "21-6 局域网开启成功（白色大框）",
                    f"白框占比 {white:.2f}，模板 {hit.score:.0f} 分",
                    "按 A 关闭提示；随后按 B 回到21-1无白色框基准",
                )
        if tpl is not None:
            option = tpl.match_one(frame, "选项标题21")
            if option.hit:
                progress = self._probe(frame, "lan_progress",
                                       ("正在开启局域网模式", "请稍等片刻"))
                if progress["hit"]:
                    return _result("lan_progress", "21-5 正在开启局域网模式",
                                   self._why(progress),
                                   "等白色大菜单出现，不要重复按组合键")
                return _result("lan_option", "21-4 设置（OPTION）",
                               f"OPTION 标题模板 {option.score:.0f} 分",
                               "按住 L+R，再按下左摇杆；等白色成功提示")
        mst = lan_ui.menu_state(frame)
        if mst.get("menu"):
            pos = mst["selected"]
            name = self._menu_name(pos)
            nxt = ("光标已在右下「设置」→ 按 A 进入 OPTION" if mst.get("settings_selected")
                   else f"当前在「{name}」→ 按方向键把光标移到右下「设置」")
            return _result(
                "lan_menu", f"红底主菜单（光标：{name}）",
                f"红底占比 {mst.get('red_ratio', 0):.2f}，选中格亮度 "
                f"{(mst.get('cells') or [0] * 10)[pos[0] * 5 + pos[1]]:.1f}",
                nxt,
            )
        if tpl is not None:
            initial = tpl.match_one(frame, "初始画面21")
            overlay = lan_ui.dialog_overlay_state(frame)
            if initial.hit and not overlay.get("present"):
                return _result(
                    "lan_initial", "21-1 初始基准画面（无任何对话框）",
                    f"初始模板 {initial.score:.0f} 分，底部无对话框/白框",
                    "基准状态：LAN 流程从这里的 X 开始；自动恢复/调试也会先等到这一页",
                )

        # ① 存档询问：进洞段的必经一步，不保存进不去
        info = self._probe(frame, "save_ask", ("要保存", "冒险记录"))
        if info["hit"]:
            return _result("save", "存档询问", self._why(info),
                           "按 A 选「是」（不保存进不去游戏）")

        # ② 目标列表：右侧白面板 + 「不指定」
        white = self._box_white(frame)
        info = self._probe(frame, "target_menu", ("不指定",), auto_invert=True)
        in_list = bool(info["hit"])
        why = self._why(info)
        if not in_list and white > 0.25:
            ask = self._probe(frame, "lair_ask", ("哪个宝可梦", "要去找"))
            if ask["hit"]:
                in_list, why = True, self._why(ask) + f" · 白面板 {white:.2f}"
        if in_list:
            dark = self._row_dark(frame) < 130
            return _result(
                "target_list", "目标列表（选不指定）", why + f" · 该行亮度 {self._row_dark(frame):.0f}",
                "光标已在「不指定」→ 直接 A" if dark else "按 ↑ 一次绕到最下面的「不指定」→ A",
                selected=dark,
            )

        # ③ 出发菜单（研究员前面的「现在就出发」）
        door = self._probe(frame, "door_menu", ("现在就出发",), auto_invert=True)
        if door["hit"]:
            return _result("door", "出发菜单（现在就出发）", self._why(door),
                           "按 A「现在就出发」，后面选「不指定」")

        # ④ 捕捉 / 替换。**必须排在「匹配中」前面**：替换页会残留
        #    「正在等待连接…… 请稍等片刻」的对话框（参考图 7-1），
        #    先认「匹配中」会把替换页误判成还在等匹配。
        cap = self._probe(frame, "cap_yes", ("捕捉",))
        if cap["hit"]:
            return _result("capture", "捕捉（要不要抓）", self._why(cap),
                           "抓：A → →×球位 → A；不抓：↓ → A")
        # 关键词用「替换同行」：「我想要替换同行宝可梦」实测会被 OCR 认成
        # 「我相替换同行宝可梦」（掉一个「要」），带「我想要」就永远匹配不上
        swap = self._probe(frame, "swap_opt", ("替换同行", "继续前进"))
        if swap["hit"]:
            return _result("swap", "抓到后（换不换）", self._why(swap),
                           "换：A；不换：↓ → A")

        # ⑤ 匹配界面 / 房间 / 匹配中
        m = self._probe(frame, "match_menu", ("一起挑战", "准备就绪"))
        if m["hit"]:
            if m["hit"] == "准备就绪":
                return _result("room", "房间里（准备就绪）", self._why(m),
                               "按 A「准备就绪」（灰的时候要等队友）")
            return _result("match_menu", "匹配界面（选挑战方式）", self._why(m),
                           "按 A 选「大家一起挑战」")
        wait = self._probe(frame, "event_panel", ("正在等待连接", "请稍等片刻"))
        if wait["hit"]:
            return _result("waiting", "匹配中（等待连接）", self._why(wait),
                           "等匹配，不用按键")

        # ⑥ 选租借
        title = self._probe(frame, "rental_title", ("按顺序选择",))
        if title["hit"]:
            banner = self.ocr.text(frame, ROI.get("rental_banner"))
            who = f"（横幅「{banner[:12]}」）" if banner else ""
            nxt = ("光标默认第 1 只，直接 A" if rental == 1
                   else f"按 ↓ ×{rental - 1} 选第 {rental} 只 → A")
            return _result("rental", "选租借" + who, self._why(title),
                           nxt + "；没轮到自己时按键会被丢掉")

        # ⑦ 选路
        route_info = self._probe(frame, "route_prompt", ("要走哪条路",))
        if route_info["hit"]:
            nxt = ("光标默认第 1 条，直接 A" if route == 1
                   else f"按 → ×{route - 1} 选第 {route} 条 → A")
            return _result("route", f"选路（方案第 {route} 条）", self._why(route_info), nxt)

        # ⑧ 对战（指令栏右下角稳定有「逃走」）
        battle = self._probe(frame, "battle_escape", ("逃走",))
        if battle["hit"]:
            return _result("battle", "对战（指令栏）", self._why(battle),
                           "按 A 打开招式菜单 → 按方案出招（神兽可极巨）")

        # 招式菜单里没有「逃走」，但底部中间一定有「极巨化」（竖排按钮）
        dm = self._probe(frame, "dynamax_btn", ("极巨化",))
        if dm["hit"]:
            return _result("move_menu", "招式菜单（选技能）", self._why(dm),
                           "按 ↓ ×(槽位-1) → A；要极巨就按 ← 再 A")

        # ⑨ 战斗后事件
        ev = self._probe(frame, "event_panel",
                         ("遇到了研究员", "遇到了背包客", "有树果掉在地上",
                          "交换成", "你希望交换"))
        if ev["hit"]:
            if ev["hit"] in ("交换成", "你希望交换"):
                return _result("researcher", "研究员（换不换）", self._why(ev),
                               "换：A；不换：↓ → A（光标默认在「是」）")
            if ev["hit"] == "遇到了背包客":
                return _result("bag", "背包客（挑道具）", self._why(ev),
                               "按清单：↓×k → A；空手：B 退出")
            if ev["hit"] == "有树果掉在地上":
                return _result("berry", "树果", self._why(ev),
                               "系统自动处理，按 A 推进就行")
            return _result("research", "研究员", self._why(ev),
                           "按 A 推进")
        bag = self._probe(frame, "bag_title", ("携带一个道具", "你可以让宝可梦"))
        if bag["hit"]:
            return _result("bag", "背包客（挑道具）", self._why(bag),
                           "按清单：↓×k → A；空手：B 退出")

        # ⑩ 结算
        settle = self._probe(frame, "settle_title", ("带回去的宝可梦", "选1只"))
        if settle["hit"]:
            return _result("settle", "总结算", self._why(settle),
                           "带走：A×3；不带走：B×3（看方案设置）")

        # ⑪ 模板兜底（文字都认不出时再看标签）
        if self.templates is not None:
            hits = self.templates.match_many(frame, list(TEMPLATE_PAGES))
            best = max(hits.values(), key=lambda r: r.score, default=None)
            if best is not None and best.hit:
                key = best.key
                page, label, nxt = TEMPLATE_PAGES[key]
                return _result(page, label, f"标签「{key}」{best.score:.0f} 分", nxt)

        # 认不出：如果对话区有字，那就是对话/过场——这正是手动玩时最常见的状态
        if str(ev.get("raw") or "").strip():
            return _result("dialog", "对话 / 过场", f"对话区读到「{str(ev['raw'])[:16]}」",
                           "按 A 继续，或等动画播完")
        return _result("unknown", "没认出已知界面", "所有判页点和标签都没命中",
                       "继续玩就行；如果这屏确实是关键页面，去「识别」页采样补标签")
