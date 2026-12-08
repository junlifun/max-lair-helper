# -*- coding: utf-8 -*-
"""识图模板：解析 Easycon .IL（JSON + base64 BMP），做区域模板匹配。

.IL 结构：
    {"name": "战斗", "searchMethod": 5, "matchDegree": 101,
     "RangeX": 1535, "RangeY": 713, "RangeWidth": 369, "RangeHeight": 114,
     "ImgBase64": "Qk2O..."}

关于 matchDegree：Easycon 里 101 表示“不设上限”，实际比较阈值写在脚本里
（v2.7 用 >94）。因此 >100 一律按 94 分处理，不能 clamp 成 99，否则永远匹配不上。
"""
from __future__ import annotations

import base64
import io
import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import cv2
import numpy as np
from PIL import Image

REF_W, REF_H = 1920, 1080
DEFAULT_THRESHOLD = 94.0
SMALL_TEMPLATE_PAD = 18  # 小图标模板的 ROI 外扩，抵消动画/压缩带来的 1~2px 偏移

# 状态分组：按当前阶段只匹配相关标签，压低单帧耗时
GROUPS: dict[str, tuple[str, ...]] = {
    "flow": (
        "现在就出发", "选路", "战斗开始", "保存", "选择", "联网确定", "乘客全部准备",
        "一起挑战", "准备就绪",
    ),
    "battle": (
        "战斗", "战斗选择", "捕捉", "替换", "助威", "使出", "极巨准备", "是否捕捉",
    ),
    "result": (
        "捉到", "闪光", "冒险失败", "失去了踪影", "失败画面",
    ),
    "move": (
        "效果绝佳1", "效果绝佳2", "效果绝佳3", "效果绝佳4",
        "有效果1", "有效果2", "有效果3", "有效果4",
    ),
}

ALL_GROUPS = tuple(GROUPS)


@dataclass
class Template:
    key: str
    name: str
    image: np.ndarray
    roi: tuple[int, int, int, int]
    threshold: float
    method: int = 5
    source: Path | None = None

    @property
    def size(self) -> tuple[int, int]:
        return self.image.shape[1], self.image.shape[0]


@dataclass
class MatchResult:
    key: str
    score: float
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)
    threshold: float = DEFAULT_THRESHOLD

    @property
    def hit(self) -> bool:
        return self.score >= self.threshold


class TemplateSet:
    """线程安全地加载标签并匹配画面，分数统一为 0~100。"""

    def __init__(self, folder: str | Path):
        self.folder = Path(folder)
        self._items: dict[str, Template] = {}
        self._lock = threading.RLock()
        self.error = ""
        self.reload()

    # ---------- 加载 ----------
    def reload(self) -> list[str]:
        items: dict[str, Template] = {}
        self.folder.mkdir(parents=True, exist_ok=True)
        for path in sorted(self.folder.glob("*.IL")):
            try:
                tpl = self._parse(path)
            except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
                self.error = f"{path.name}: {exc}"
                continue
            if tpl is not None:
                items[tpl.key] = tpl
        with self._lock:
            self._items = items
        return sorted(items)

    def _parse(self, path: Path) -> Template | None:
        data = json.loads(path.read_text(encoding="utf-8"))
        name = str(data.get("name") or path.stem)
        raw = base64.b64decode(str(data.get("ImgBase64") or ""))
        if not raw:
            return None
        with Image.open(io.BytesIO(raw)) as img:
            bgr = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2BGR)
        if bgr.size == 0:
            return None

        x = int(data.get("RangeX") or 0)
        y = int(data.get("RangeY") or 0)
        w = int(data.get("RangeWidth") or REF_W)
        h = int(data.get("RangeHeight") or REF_H)
        if w <= 0 or h <= 0:
            x, y, w, h = 0, 0, REF_W, REF_H

        degree = float(data.get("matchDegree", 95))
        threshold = DEFAULT_THRESHOLD if degree > 100 else max(1.0, degree)

        # 模板和 ROI 一样大时，外扩搜索区，避免 1px 抖动直接判 0
        if bgr.shape[1] + 2 >= w and bgr.shape[0] + 2 >= h:
            x -= SMALL_TEMPLATE_PAD
            y -= SMALL_TEMPLATE_PAD
            w += SMALL_TEMPLATE_PAD * 2
            h += SMALL_TEMPLATE_PAD * 2

        x = max(0, min(REF_W - 1, x))
        y = max(0, min(REF_H - 1, y))
        w = max(1, min(REF_W - x, w))
        h = max(1, min(REF_H - y, h))
        return Template(
            key=path.stem, name=name, image=bgr, roi=(x, y, w, h),
            threshold=threshold, method=int(data.get("searchMethod", 5)), source=path,
        )

    # ---------- 查询 ----------
    def names(self) -> list[str]:
        with self._lock:
            return sorted(self._items)

    def get(self, key: str) -> Template | None:
        with self._lock:
            return self._items.get(key)

    def threshold(self, key: str, fallback: float | None = None) -> float:
        tpl = self.get(key)
        if tpl is not None:
            return tpl.threshold
        return DEFAULT_THRESHOLD if fallback is None else fallback

    def group_names(self, group: str) -> list[str]:
        return [k for k in GROUPS.get(group, ()) if self.get(k) is not None]

    # ---------- 匹配 ----------
    @staticmethod
    def _prepare(frame: np.ndarray) -> np.ndarray:
        if frame is None or frame.size == 0:
            return np.zeros((REF_H, REF_W, 3), np.uint8)
        h, w = frame.shape[:2]
        if (w, h) != (REF_W, REF_H):
            frame = cv2.resize(frame, (REF_W, REF_H), interpolation=cv2.INTER_AREA)
        return frame

    def match_one(self, frame: np.ndarray, key: str) -> MatchResult:
        tpl = self.get(key)
        if tpl is None:
            return MatchResult(key, 0.0, threshold=DEFAULT_THRESHOLD)
        frame = self._prepare(frame)
        x, y, w, h = tpl.roi
        roi = frame[y:y + h, x:x + w]
        th, tw = tpl.image.shape[:2]
        if roi.shape[0] < th or roi.shape[1] < tw:
            return MatchResult(key, 0.0, threshold=tpl.threshold)
        res = cv2.matchTemplate(roi, tpl.image, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        rect = (x + int(max_loc[0]), y + int(max_loc[1]), tw, th)
        return MatchResult(key, round(float(max_val) * 100.0, 2), rect, tpl.threshold)

    def match_many(self, frame: np.ndarray, keys: Iterable[str]) -> dict[str, MatchResult]:
        frame = self._prepare(frame)
        out: dict[str, MatchResult] = {}
        for key in keys:
            out[key] = self.match_one(frame, key)
        return out

    def best(self, frame: np.ndarray, keys: Iterable[str]) -> MatchResult:
        results = self.match_many(frame, keys)
        if not results:
            return MatchResult("", 0.0)
        return max(results.values(), key=lambda r: r.score)

    def best_hit(self, frame: np.ndarray, keys: Iterable[str]) -> MatchResult | None:
        hits = [r for r in self.match_many(frame, keys).values() if r.hit]
        if not hits:
            return None
        return max(hits, key=lambda r: r.score)

    # ---------- 采样 ----------
    def add_from_frame(self, name: str, frame: np.ndarray,
                       rect: tuple[int, int, int, int], threshold: float = 94.0) -> Path:
        """把画面上框选的一块存成 .IL，供以后识别使用。rect 按 1920x1080 坐标。"""
        frame = self._prepare(frame)
        x, y, w, h = rect
        x = max(0, min(REF_W - 1, int(x)))
        y = max(0, min(REF_H - 1, int(y)))
        w = max(4, min(REF_W - x, int(w)))
        h = max(4, min(REF_H - y, int(h)))
        crop = frame[y:y + h, x:x + w]
        ok, buf = cv2.imencode(".bmp", crop)
        if not ok:
            raise ValueError("截图编码失败")
        payload = {
            "name": name,
            "searchMethod": 5,
            "matchDegree": int(threshold),
            "RangeX": x, "RangeY": y, "RangeWidth": w, "RangeHeight": h,
            "ImgBase64": base64.b64encode(buf.tobytes()).decode("ascii"),
        }
        path = self.folder / f"{name}.IL"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        self.reload()
        return path
