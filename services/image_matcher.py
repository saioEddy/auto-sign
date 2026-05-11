# -*- coding: utf-8 -*-
"""屏幕截图与 OpenCV 模板匹配（非业务层，仅图像工具）。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional, Tuple

import cv2
import numpy as np
import pyautogui


def _read_template_bgr(path: Path) -> np.ndarray:
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise FileNotFoundError(f"无法读取模板图片: {path}")
    return img


def screenshot_bgr() -> np.ndarray:
    """全屏截图，BGR uint8。"""
    pil = pyautogui.screenshot()
    rgb = np.array(pil)
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def match_template_multiscale(
    screen_bgr: np.ndarray,
    template_path: Path,
    threshold: float,
    scales: List[float],
) -> Optional[Tuple[int, int, int, int, float]]:
    """
    多尺度模板匹配，返回最佳匹配 (x, y, w, h, score)；无匹配返回 None。
    """
    tpl_orig = _read_template_bgr(template_path)
    best: Optional[Tuple[int, int, int, int, float]] = None

    for scale in scales:
        if scale <= 0:
            continue
        tw = max(1, int(tpl_orig.shape[1] * scale))
        th = max(1, int(tpl_orig.shape[0] * scale))
        tpl = cv2.resize(tpl_orig, (tw, th), interpolation=cv2.INTER_AREA)
        if tpl.shape[0] > screen_bgr.shape[0] or tpl.shape[1] > screen_bgr.shape[1]:
            continue
        result = cv2.matchTemplate(screen_bgr, tpl, cv2.TM_CCOEFF_NORMED)
        _min_val, max_val, _min_loc, max_loc = cv2.minMaxLoc(result)
        if best is None or max_val > best[4]:
            best = (max_loc[0], max_loc[1], tw, th, float(max_val))

    if best is None:
        return None
    x, y, w, h, score = best
    if score < threshold:
        return None
    return x, y, w, h, score


def center_of_rect(rect: Tuple[int, int, int, int]) -> Tuple[int, int]:
    x, y, w, h = rect
    return x + w // 2, y + h // 2


def rect_from_match(match: Tuple[int, int, int, int, float]) -> Tuple[int, int, int, int]:
    return match[0], match[1], match[2], match[3]
