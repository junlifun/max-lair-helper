# -*- coding: utf-8 -*-
"""21 系列参考图：游戏内主菜单光标、底部对话框与成功白框的视觉判据。

坐标按 1280x720 参考图取，所有输入先缩放到参考尺寸再计算；这样采集卡输出
1280x720 或 1920x1080 都能用同一套阈值。这里只做纯图像判断，不发按键。
"""
from __future__ import annotations

from typing import Any

import cv2
import numpy as np

REF_W, REF_H = 1280, 720

# 红底主菜单 2 行 × 5 列，坐标是每个圆形图标的中心（1280x720）。
# 21-2 光标在左上「图鉴」，21-3/21-7 光标在右下「设置」；选中项图标底色
# 会从白变成近黑，所以用 10 个格子中心的实际平均亮度定位，而不是数按键。
MENU_ROWS = 2
MENU_COLS = 5
MENU_CENTERS = (
    (150, 168), (395, 168), (638, 168), (878, 168), (1118, 168),
    (150, 400), (395, 400), (638, 400), (878, 400), (1118, 400),
)
MENU_NAMES = (
    ("图鉴", "宝可梦", "包包", "联盟卡", "记录"),
    ("城镇地图", "宝可梦露营", "神秘礼物", "VS", "设置"),
)
SETTINGS_CELL = (1, 4)
_CELL_INSET = 22          # 只取圆心附近 44x44，避开外圈和左侧箭头
_SELECTED_MEAN = 100.0   # 选中格实测 27.9~35.8，未选中 >= 199
_BRIGHT_MEAN = 150.0     # 未选中格至少 8 个必须保持亮色
_RED_RATIO_MIN = 0.45    # 菜单实测红底占比 0.63；洞窟/OPTION 均 <0.01


def _prepare(frame: np.ndarray | None) -> np.ndarray | None:
    if frame is None or getattr(frame, "size", 0) == 0:
        return None
    img = frame
    if img.ndim != 3 or img.shape[2] < 3:
        return None
    img = img[:, :, :3]
    h, w = img.shape[:2]
    if (w, h) != (REF_W, REF_H):
        img = cv2.resize(img, (REF_W, REF_H), interpolation=cv2.INTER_AREA)
    return img


def _red_ratio(img: np.ndarray) -> float:
    """红底主菜单占比：R 高、且明显高于 G/B。"""
    b, g, r = cv2.split(img)
    ri, gi, bi = r.astype(np.int16), g.astype(np.int16), b.astype(np.int16)
    red = (ri > 140) & ((ri - gi) > 60) & ((ri - bi) > 40)
    return float(red.mean())


def menu_state(frame: np.ndarray | None) -> dict[str, Any]:
    """识别红底主菜单，并返回光标当前所在的格子。

    返回值：
      menu       是否确认是 21-2/21-3/21-7 这类红底十图标主菜单
      selected   (行, 列)，0 起始；未确认时为 None
      cells      10 个格子中心 44x44 的平均亮度（日志/排障用）
      red_ratio  红底像素占比
      settings_selected  光标是否已确认停在右下「设置」且该格已变暗
    """
    img = _prepare(frame)
    out: dict[str, Any] = {
        "menu": False, "selected": None, "cells": [], "red_ratio": 0.0,
        "settings_selected": False,
    }
    if img is None:
        return out
    red = _red_ratio(img)
    cells = [
        float(img[cy - _CELL_INSET:cy + _CELL_INSET,
                  cx - _CELL_INSET:cx + _CELL_INSET].mean())
        for cx, cy in MENU_CENTERS
    ]
    dark = [i for i, v in enumerate(cells) if v < _SELECTED_MEAN]
    bright = sum(1 for v in cells if v > _BRIGHT_MEAN)
    out.update(cells=[round(v, 1) for v in cells], red_ratio=round(red, 3))
    if red < _RED_RATIO_MIN or len(dark) != 1 or bright < 8:
        return out
    idx = dark[0]
    row, col = divmod(idx, MENU_COLS)
    selected = (row, col)
    out.update(
        menu=True,
        selected=selected,
        settings_selected=(selected == SETTINGS_CELL and cells[idx] < _SELECTED_MEAN),
    )
    return out


def dialog_overlay_state(frame: np.ndarray | None) -> dict[str, Any]:
    """看画面下方是否有压住洞窟地面的对话框/菜单条。

    21-1 基准图下方只有橙黄色地面（暗条、白底占比都为 0）；21-2/21-4/21-7
    的底部菜单框暗像素约 0.33~0.36，21-6 成功白框白像素约 0.81。
    这里只回答“底部有框”，不能单独据此判断是哪一种框；基准判定还要配合
    初始画面模板。
    """
    img = _prepare(frame)
    out: dict[str, Any] = {"present": False, "dark_ratio": 0.0, "white_ratio": 0.0}
    if img is None:
        return out
    x0, x1 = int(REF_W * 0.10), int(REF_W * 0.90)
    y0, y1 = int(REF_H * 0.72), int(REF_H * 0.92)
    band = img[y0:y1, x0:x1]
    if band.size == 0:
        return out
    dark = float((band.max(axis=2) < 60).mean())
    white = float((band.min(axis=2) > 235).mean())
    out.update(
        dark_ratio=round(dark, 3),
        white_ratio=round(white, 3),
        present=(dark > 0.06 or white > 0.12),
    )
    return out


def white_panel_ratio(frame: np.ndarray | None) -> float:
    """画面中央大面积近白面板的占比：21-6 实测 0.94，主菜单/OPTION <0.18。"""
    img = _prepare(frame)
    if img is None:
        return 0.0
    x0, x1 = int(REF_W * 0.17), int(REF_W * 0.83)
    y0, y1 = int(REF_H * 0.08), int(REF_H * 0.92)
    roi = img[y0:y1, x0:x1]
    if roi.size == 0:
        return 0.0
    return float((roi.min(axis=2) > 240).mean())

