# -*- coding: utf-8 -*-
"""OCR 判页：裁一小块画面认关键词，用来判断当前停在哪一页。

三条实测结论决定了这个模块的写法：

1. **只认单行小区域**。260x32 的条带 0.02~0.10 秒，420x75 的两行要 1.2~1.7 秒，
   整屏 2.0 秒。状态机只能用前者，所以 ROI 一律压到一行字。
2. **关键词用"包含 + 容错"，不用全等**。实测会把「帧」认成「顿」、「运行」认成
   「运行台」、「0:18」认成「Q:」。全等匹配会大面积漏判。
3. **认不出就返回空字符串**，由调用方决定兜底动作，绝不能抛异常打断状态机。

ROI 坐标系统一按 1920x1080 写，内部按实际帧尺寸换算，采集卡输出 720p 也不用手改。
"""
from __future__ import annotations

import difflib
import threading
import time
from typing import Iterable

import cv2
import numpy as np

REF_W, REF_H = 1920, 1080

# 常用 ROI（1920x1080 坐标），都是"一行字"的高度。
# 实测：720p 下裁出 260x32 时 4/4 命中、21~115ms；高度加到 40px 以上会掉到 1 秒。
# 所以这里的框都按"刚好一行字"标，不要放大到整块对话框。
ROI = {
    # ① 洞口开房
    "door_menu": (1300, 620, 340, 200),      # 现在就出发
    "target_menu": (1320, 752, 260, 60),    # 不指定（目标列表最下面一项）
    # 目标列表弹出时，下方对话框一定会问这句；「不指定」那张小条偶尔会被
    # 动画/字体描边干扰，两个信号取其一，避免漏判后多按一次 A 选错神兽
    "lair_ask": (400, 890, 580, 60),        # 请问您要去找哪个宝可梦呢？
    "save_ask": (400, 880, 520, 56),        # 要保存目前为止的冒险记录吗？（正文实测 y=886~929）
    "match_menu": (1320, 712, 460, 104),    # 一起挑战 (1370,748) / 准备就绪 (1412,748)，实测两行都要留
    "room_ready": (1400, 735, 260, 46),     # 准备就绪！（旧框，保留兼容）
    # ② 选租借
    "rental_title": (22, 68, 390, 48),      # 按顺序选择
    "rental_banner": (1580, 0, 340, 62),    # <昵称>选择中
    # ③ 选路
    "route_prompt": (505, 880, 380, 56),    # 要走哪条路？（实测 x=538 y=886 h=43）
    "route_prompt_wide": (0, 780, 1500, 280),  # 兜底：提示位置不固定时扫下方大半幅
    # ④ 对战
    "waiting_wide": (260, 790, 1400, 210),  # 匹配中：正在等待连接……请稍等片刻（位置会漂）
    # 底部对话框：白框（研究员/出发/存档）和黑条（对战/捕获/等待）都在这一带
    "dialog_band": (90, 855, 1760, 200),   # 变化检测 + 存切片
    "dialog_l1": (90, 875, 1760, 62),      # 第一行文字（实测 y≈891）
    "dialog_l2": (90, 960, 1760, 62),      # 第二行文字（实测 y≈970）
    # 战斗：目标选择页（顶部神兽名字 + 中间已选目标名字）
    "battle_top_name": (700, 15, 620, 130),      # 顶部血条上的神兽名字（5-3 实测）
    "battle_target_info": (820, 370, 400, 120),   # 目标框：名字+「有效果/效果不好」（选宝可梦页独有）
    "battle_target_name": (830, 375, 330, 80),   # 中间黑色胶囊里已选目标的名字
    "settle_menu": (1380, 400, 400, 420),     # 选1只页面按 A 弹出的菜单（位置随选中行浮动）
    "detail_name": (1080, 40, 430, 90),       # 详细页顶部名字（17-4 实测 1110,60 225x45）
    "summary_panel": (90, 120, 430, 270),     # 查看详细页左上：名字/属性/初训家/ID No.
    "battle_escape": (1565, 975, 210, 52),  # 逃走（战斗指令栏唯一稳定词）
    "battle_cheer": (1500, 700, 420, 120),  # 指令栏上半格：倒下时这里会变成「助威」
    "dynamax_btn": (1035, 898, 230, 72),    # 极巨化（竖排，慢，仅作兜底）
    # ⑤ 捕捉
    "cap_yes": (1655, 906, 190, 62),        # 捕捉（实测 y=912 h=55）
    "cap_no": (1640, 994, 220, 56),         # 不捕捉（实测 y=1000 h=46）
    "swap_opt": (1060, 795, 670, 215),      # 我想替换同行 / 维持现状继续前进（两行）
    # ⑥ 战斗后事件
    "event_line": (515, 882, 430, 52),      # 事件正文（实测 y=886~929，原来裁掉了下半行）
    # 事件/选路共用同一块对话框正文区：一次识别就能分辨「事件、提问、选路」，
    # 比每轮分别查三块 ROI 省 3 倍时间（实测单次 20~60ms）
    "event_panel": (400, 880, 570, 54),
    "bag_title": (20, 95, 350, 45),         # 你可以让宝可梦…携带一个道具
    "researcher_ask": (400, 882, 500, 56),  # 你希望交换成别的租用宝可梦吗？（实测 y=888 h=43）
    # ⑧ 结算
    "ball_name": (1430, 660, 330, 80),     # 选球列表当前球名（14-2 实测 (1455,681) 132x47）
    "settle_title": (600, 110, 800, 260),   # 「捉到宝可梦了！」+「选1只要带回去的宝可梦吧！」两行
    # A 确认「不带回」之后的后续三屏（17-10 / 17-11 / 17-13 实测）：
    # 过场气泡直接用 dialog_l1/l2；报酬页和洞口记录用下面三块。
    "reward_title": (1150, 85, 500, 90),    # 「获得了报酬！」顶部黑条（17-11）
    "reward_next": (1130, 820, 640, 110),   # 报酬页「下一步」黑按钮（17-11）
    "door_record": (400, 940, 800, 90),     # 洞口研究员「完好地写下了记录。」（17-13）

    # —— 恢复流程：HOME 主界面 / 关闭游戏 / 选用户（19-x）——
    "home_hint": (1000, 995, 750, 75),      # 主界面底部提示条：有「关闭软件」= 游戏还在跑
    "home_close_tip": (900, 410, 560, 110), # 「将关闭正在运行的软件。」
    "home_closing": (800, 430, 360, 100),   # 「正在关闭……」
    "user_pick": (60, 495, 520, 80),        # 「由谁来游玩软件？」

    # —— 21 系列：游戏内 OPTION 开启本地局域网模式（1280x720 参考图 ×1.5）——
    "lan_option_title": (760, 25, 520, 140),  # 大标题 OPTION（单行识别即可）
    "lan_progress": (500, 880, 820, 140),     # 正在开启局域网模式…… / 请稍等片刻。
    "lan_success": (540, 245, 700, 110),      # 大白色提示第一行：已切换为局域网模式。
}

# 洞口右侧那块白面板：目标列表和「现在就出发」菜单都画在这里。
# 只看亮度不看字（白色占比 > 0.25 就算有面板）——参考图实测：
# 对话/洞窟背景 0.00，出发菜单 0.58，目标列表 0.69~0.73。
# 用途：把「目标提问」这个 OCR 信号限制在面板真的出现之后，
# 因为「请问您要去找哪个宝可梦呢？」会先随对话出现一屏，列表才跟着出来。
LAIR_BOX = (1325, 580, 265, 260)

# ROI 的中文名，日志里直接说「选租借标题」而不是 rental_title
ROI_NAME = {
    "door_menu": "洞口菜单",
    "target_menu": "目标列表",
    "lair_ask": "目标提问",
    "save_ask": "存档询问",
    "match_menu": "联机菜单",
    "room_ready": "房间准备",
    "rental_title": "选租借标题",
    "rental_banner": "选租借轮次",
    "route_prompt": "选路提示",
    "route_prompt_wide": "选路提示（宽）",
    "waiting_wide": "匹配等待（宽）",
    "dialog_band": "底部对话带",
    "dialog_l1": "对话第一行",
    "dialog_l2": "对话第二行",
    "battle_top_name": "顶部神兽名字",
    "battle_target_name": "已选目标名字",
    "settle_menu": "宝可梦选择菜单",
    "detail_name": "详情页名字",
    "summary_panel": "宝可梦详情面板",
    "battle_escape": "战斗指令栏",
    "battle_cheer": "战斗指令栏（助威）",
    "dynamax_btn": "极巨化按钮",
    "cap_yes": "捕捉选项",
    "cap_no": "不捕捉选项",
    "swap_opt": "替换选项",
    "event_line": "事件提示",
    "event_panel": "对话正文",
    "bag_title": "背包客标题",
    "researcher_ask": "研究员提问",
    "ball_name": "选球列表球名",
    "settle_title": "结算标题",
    "reward_title": "报酬页标题",
    "reward_next": "报酬页下一步",
    "door_record": "洞口记录对话",
    "home_hint": "主界面底部提示",
    "home_close_tip": "关闭软件确认框",
    "home_closing": "正在关闭提示",
    "user_pick": "选择用户页",
    "lan_option_title": "OPTION 标题",
    "lan_progress": "开启局域网进度提示",
    "lan_success": "局域网开启成功提示",
}


def roi_label(key: str) -> str:
    return ROI_NAME.get(key, key)

# 背包客的 5 个道具位（竖排，间距 86px，名字右对齐到 x≈1230）
ITEM_SLOTS = (
    (900, 112, 340, 44),
    (900, 197, 340, 44),
    (900, 284, 340, 44),
    (900, 370, 340, 44),
    (900, 457, 340, 44),
)

# 招式菜单里 4 个招式的属性词位置（在招名下方一行）
MOVE_ATTR_SLOTS = (
    (1360, 695, 210, 40),
    (1360, 797, 210, 40),
    (1360, 900, 210, 40),
    (1360, 1015, 210, 40),
)

# 极巨大冒险途中背包客能给的 23 种携带道具（整份池子，每次抽 5 个）
ITEMS = (
    "生命宝珠", "达人带", "博识眼镜", "力量头带", "广角镜", "光粉", "进化奇石",
    "先制之爪", "贝壳之铃", "吃剩的东西", "气势头带", "气势披带", "白色香草",
    "弱点保险", "打空保险",
    "青草种子", "薄雾种子", "电气种子", "精神种子",
    "苹野果", "木子果", "文柚果",
    "一般宝石",
)


def _norm(text: str) -> str:
    """去掉空白和常见标点，OCR 有时会把标点粘在字上。"""
    drop = " \t\r\n:：·．.,，。!！?？()（）[]【】「」\"'`~-_/\\|"
    out = []
    for ch in str(text or ""):
        if ch in drop:
            continue
        out.append(ch)
    return "".join(out)


class OcrReader:
    """懒加载的 OCR 读取器。模型加载约 0.3 秒，首次调用时才付这个成本。"""

    def __init__(self, min_score: float = 0.35, enabled: bool = True,
                 tolerance: float = 0.74):
        self.min_score = float(min_score)
        self.tolerance = float(tolerance)
        self.enabled = bool(enabled)
        self._engine = None
        self._lock = threading.RLock()
        self._tried = False
        self.error = ""

    # ---------- 生命周期 ----------
    def _ensure(self):
        if self._engine is not None or self._tried:
            return self._engine
        with self._lock:
            if self._engine is not None or self._tried:
                return self._engine
            self._tried = True
            if not self.enabled:
                self.error = "OCR 已在设置里关闭"
                return None
            try:
                from rapidocr_onnxruntime import RapidOCR
            except Exception as exc:  # noqa: BLE001 - 缺依赖要能在界面上看到原因
                self.error = f"缺少 rapidocr-onnxruntime：{exc}"
                return None
            # onnxruntime 默认用满所有 CPU 核：跑图时 OCR 一下就把整机拉到 100%。
            # 这里把它限制到 2 个线程（识别耗时略增，但不再抢游戏/其他工作的 CPU）。
            try:
                from rapidocr_onnxruntime import utils as _rc_utils
                if not getattr(_rc_utils, "_dsh_limited", False):
                    _orig_sess = _rc_utils.InferenceSession

                    def _limited_session(*args, **kwargs):
                        opts = kwargs.get("sess_options")
                        if opts is not None:
                            try:
                                opts.intra_op_num_threads = 2
                                opts.inter_op_num_threads = 1
                            except Exception:  # noqa: BLE001
                                pass
                        return _orig_sess(*args, **kwargs)

                    _rc_utils.InferenceSession = _limited_session
                    _rc_utils._dsh_limited = True
                    _rc_utils._dsh_orig_sess = _orig_sess
            except Exception:  # noqa: BLE001
                pass
            try:
                # 构造参数才真正控制 RapidOCR 初始化哪些模型。游戏文字均为正向；
                # 方向分类器对本工具无用，直接不加载。默认保留检测器供多行/复杂布局使用，
                # 单行纯文字 ROI 可在 read(rec_only=True) 中临时绕过检测器，仅跑识别模型。
                self._engine = RapidOCR(use_text_det=True, use_angle_cls=False)
            except Exception as exc:  # noqa: BLE001
                self.error = f"OCR 初始化失败：{exc}"
                return None
        return self._engine

    @property
    def available(self) -> bool:
        return self._ensure() is not None

    # ---------- 读取 ----------
    def read(self, frame: np.ndarray | None, rect: tuple[int, int, int, int] | None = None,
             invert: bool = False, rec_only: bool = False) -> list[tuple[str, float]]:
        """读一块区域，返回 [(文字, 置信度)]。区域必须是单行字。"""
        engine = self._ensure()
        if engine is None or frame is None or getattr(frame, "size", 0) == 0:
            return []

        x, y, w, h = rect or (0, 0, REF_W, REF_H)
        fh, fw = frame.shape[:2]
        kx, ky = fw / float(REF_W), fh / float(REF_H)
        x0, y0 = int(x * kx), int(y * ky)
        x1, y1 = int((x + w) * kx), int((y + h) * ky)
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(fw, x1), min(fh, y1)
        if x1 - x0 < 8 or y1 - y0 < 6:
            return []
        crop = frame[y0:y1, x0:x1]
        # 不做放大：实测把小图放大反而更慢更糊，原生裁切准确率才稳
        if invert:
            crop = cv2.bitwise_not(crop)

        try:
            with self._lock:
                # RapidOCR 1.x 的 __call__(use_det=False/...) 只是被忽略的 kwargs：
                # 旧写法实际每次都会跑检测 + 方向分类 + 识别，复杂背景 ROI 可慢到秒级。
                # 真正绕过检测必须切换实例的 use_text_det；只需单行识别的小 ROI 用 rec_only=True。
                previous = engine.use_text_det
                engine.use_text_det = not rec_only
                try:
                    res, _ = engine(crop)
                finally:
                    engine.use_text_det = previous
        except Exception as exc:  # noqa: BLE001
            self.error = f"OCR 识别异常：{exc}"
            return []

        out: list[tuple[str, float]] = []
        for item in res or []:
            try:
                text, score = str(item[1]), float(item[2])
            except (IndexError, TypeError, ValueError):
                continue
            if text and score >= self.min_score:
                out.append((text, score))
        return out

    def text(self, frame: np.ndarray | None, rect: tuple[int, int, int, int] | None = None,
             invert: bool = False, rec_only: bool = False) -> str:
        """读一块区域，返回拼接后的字符串（多块直接相连，便于做包含判断）。"""
        return "".join(t for t, _ in self.read(frame, rect, invert, rec_only=rec_only))

    def find(self, frame: np.ndarray | None, rect: tuple[int, int, int, int] | None,
             keywords: Iterable[str], invert: bool = False, rec_only: bool = False) -> str:
        """返回第一个命中的关键词，全不命中返回空串。"""
        return self.probe(frame, rect, keywords, invert, rec_only=rec_only).get("hit", "")

    def probe(self, frame: np.ndarray | None, rect: tuple[int, int, int, int] | None,
              keywords: Iterable[str], invert: bool = False,
              auto_invert: bool = False, rec_only: bool = False) -> dict:
        """识别并给出判据：命中词 + 实际读到的原文 + 置信度 + 耗时。

        日志必须能回答「它到底看到了什么才这么判断」，所以这里把原始文本一起带出去。

        auto_invert：菜单项被选中时是「黑底白字」，没选中时是「白底黑字」，
        同一块 ROI 两种极性都会出现。设 True 时先按正常极性认，认不出再反色认一次——
        只多花一次 OCR，换来「选中/未选中」都能认出来。
        """
        info = self._probe_once(frame, rect, keywords, invert, rec_only=rec_only)
        if info["hit"] or not auto_invert:
            return info
        alt = self._probe_once(frame, rect, keywords, not invert, rec_only=rec_only)
        if alt["hit"]:
            alt["inverted"] = True
            return alt
        return info      # 都没命中就返回原极性那次，raw 更接近人眼看到的

    def _probe_once(self, frame: np.ndarray | None, rect: tuple[int, int, int, int] | None,
                    keywords: Iterable[str], invert: bool, rec_only: bool = False) -> dict:
        t0 = time.perf_counter()
        pairs = self.read(frame, rect, invert, rec_only=rec_only)
        raw = "".join(t for t, _ in pairs)
        score = max((s for _, s in pairs), default=0.0)
        hit = ""
        if raw:
            for kw in keywords:
                if self.match(raw, kw):
                    hit = kw
                    break
        return {
            "hit": hit,
            "raw": raw,
            "score": score,
            "ms": (time.perf_counter() - t0) * 1000.0,
        }

    # ---------- 匹配 ----------
    def match(self, text: str, keyword: str, tolerance: float | None = None) -> bool:
        return self._match(text, keyword, self.tolerance if tolerance is None else tolerance)

    @staticmethod
    def _match(text: str, keyword: str, tolerance: float = 0.74) -> bool:
        """包含匹配 + 容错。短词（≤2 字）不做容错，否则到处误中。"""
        a, b = _norm(text), _norm(keyword)
        if not b:
            return False
        if b in a:
            return True
        if len(b) <= 2:
            return False
        # 在文本里开长度相近的窗口比相似度，容忍漏字/多字/错一字
        best = 0.0
        for size in range(max(2, len(b) - 1), len(b) + 2):
            for i in range(0, max(1, len(a) - size + 1)):
                ratio = difflib.SequenceMatcher(None, b, a[i:i + size]).ratio()
                if ratio > best:
                    best = ratio
                    if best >= 0.995:
                        return True
        return best >= tolerance

    @staticmethod
    def match_item(text: str) -> str:
        """把 OCR 读到的道具名还原成 23 项白名单里的名字，认不准返回空串。

        实测背包客 5 个道具能读错 2 个（气势头带→气垫头带、电气种子→由气种子），
        所以必须容错；但「四个 X 种子」只差首字，容错又可能指错人。
        规则：取相似度最高的一项，且必须与第二名拉开差距，否则当没读到。
        宁可漏选，不能错选——错选的道具会跟着宝可梦打完整场。
        """
        t = _norm(text)
        if not t:
            return ""
        scored = sorted(
            ((difflib.SequenceMatcher(None, t, _norm(n)).ratio(), n) for n in ITEMS),
            reverse=True,
        )
        best_ratio, best = scored[0]
        second = scored[1][0] if len(scored) > 1 else 0.0
        if best_ratio < 0.72 or (best_ratio - second) < 0.12:
            return ""
        return best


class Timer:
    """给日志打耗时用的小工具。"""

    def __init__(self):
        self.t0 = time.time()

    @property
    def ms(self) -> int:
        return int((time.time() - self.t0) * 1000)
