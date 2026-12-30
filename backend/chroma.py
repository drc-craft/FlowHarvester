"""幕布颜色采样、逐帧解混与联合包围盒布局。"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image


# 与初代猫娘视觉头围对齐的预设动作占比表
POSE_BOX_RATIO: Dict[str, float] = {
    "walk_move": 0.88,
    "window_sit": 0.76,
    "snack_drink": 0.80,
    "tantrum_sit_thump": 0.76,
    "idle_happy": 0.90,
    "bottom_edge_peek": 0.78,
    "idle_calm": 0.92,
    "idle_playful": 0.92,
    "drag_lifted": 0.92,
    "dizzy_overload": 0.90,
    "busy_overload": 0.88,
    "happy_tail_hug": 0.88,
    "edge_peek": 0.84,
    "peek_bottom": 0.86,
    "work_focus": 0.78,
    "work_typing": 0.76,
    "think_r1": 0.78,
    "sleep_cushion": 0.78,
    "drink_boba": 0.76,
    "music_chill": 0.76,
    "angry_pout": 0.68,
    "catloaf_calm": 0.74,
    "catloaf_playful": 0.74,
}


def _hex_to_rgb_array(hex_color: str) -> np.ndarray:
    """将 #00FF00 解析为 float32 RGB 数组"""
    cleaned = hex_color.strip().lstrip("#").replace("0x", "").replace("0X", "")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", cleaned):
        return np.array([0.0, 255.0, 0.0], dtype=np.float32)
    return np.array(
        [int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)],
        dtype=np.float32,
    )


# ==================== 核心算法模块（移植自 MochiDesk 已验证管线） ====================

def detect_bottom_white_ledge(rgb: np.ndarray) -> int:
    """针对 peek_bottom：自动检测画面底部残留的水平白条高度并返回需裁掉的像素数"""
    h, w, _ = rgb.shape
    max_scan = h // 4
    crop_px = 0
    for offset in range(1, max_scan + 1):
        row = rgb[h - offset]
        white_mask = (row[:, 0] > 220) & (row[:, 1] > 220) & (row[:, 2] > 220)
        if np.count_nonzero(white_mask) > int(w * 0.32):
            crop_px = offset
        elif crop_px > 0:
            crop_px = min(max_scan, crop_px + 2)
            break
    return crop_px


def sample_screen_bg(rgb_u8: np.ndarray, fallback: np.ndarray) -> np.ndarray:
    """至少两个角颜色一致时，使用可信角块的中位色。"""
    h, w = rgb_u8.shape[:2]
    p = max(1, min(20, h // 16, w // 16))
    corners = np.array([np.median(block, axis=(0, 1)) for block in (
        rgb_u8[:p, :p], rgb_u8[:p, -p:], rgb_u8[-p:, :p], rgb_u8[-p:, -p:]
    )], dtype=np.float32)
    close = np.max(np.abs(corners[:, None] - corners), axis=2) <= 36
    counts = close.sum(axis=1)
    if counts.max() < 2:
        return fallback
    best = min(np.flatnonzero(counts == counts.max()), key=lambda i: np.linalg.norm(corners[i] - fallback))
    return np.median(corners[close[best]], axis=0)


def track_screen(rgb, previous, reference, anchor="center", initial=False):
    """多边分块投票，拒绝遮挡和突变。失去可信观测时冻结。"""
    h, w = rgb.shape[:2]
    p = max(1, min(12, h // 24, w // 24))
    blocks = []
    for t in (.08, .3, .5, .7, .92):
        x, y = int(t * (w-p)), int(t * (h-p))
        edges = {"top":rgb[:p,x:x+p], "bottom_edge":rgb[-p:,x:x+p],
                 "left_edge":rgb[y:y+p,:p], "right_edge":rgb[y:y+p,-p:]}
        for edge, block in edges.items():
            if edge == anchor:
                continue
            color = np.median(block, axis=(0,1))
            if np.mean(np.max(np.abs(block-color), axis=2) <= 18) >= .8:
                blocks.append((edge, color))
    if len(blocks) < 4:
        return previous
    colors = np.array([c for _, c in blocks], dtype=np.float32)
    eligible = np.ones(len(colors), dtype=bool)
    if not initial:
        eligible &= np.max(np.abs(colors - previous), axis=1) <= 36
        eligible &= np.max(np.abs(colors - reference), axis=1) <= 80
    nearby = np.max(np.abs(colors[:,None] - colors), axis=2) <= 18
    groups = []
    for i in np.flatnonzero(eligible):
        ids = np.flatnonzero(nearby[i] & eligible)
        sides = {blocks[j][0] for j in ids}
        if len(ids) >= 4 and len(sides) >= 2:
            groups.append((len(sides), len(ids), -float(np.linalg.norm(colors[i]-previous)), i))
    if not groups:
        return previous
    best = max(groups)[-1]
    measured = np.median(colors[nearby[best] & eligible], axis=0)
    return measured if initial else previous + .25 * (measured - previous)


def _interior_details(candidate: np.ndarray, max_area: int) -> np.ndarray:
    """标记不接触四边且面积不超过阈值的同色区域。"""
    _, labels, stats, _ = cv2.connectedComponentsWithStats(candidate.astype(np.uint8), connectivity=8)
    keep = stats[:, cv2.CC_STAT_AREA] <= max_area
    keep[0] = False
    keep[labels[[0, -1], :]] = False
    keep[labels[:, [0, -1]]] = False
    return keep[labels]


def chroma_unmix_rgba(
    rgb_u8: np.ndarray, bg_rgb: np.ndarray, choke: float = 0.06,
    despill_strength: float = 0.70, protect_interior_color: bool = False,
    interior_hole_min_area: int = 800,
) -> Image.Image:
    """投影到去亮度的幕布色向量，用垂直分量抑制相邻色相的误扣。"""
    rgb = rgb_u8.astype(np.float32)
    bg = np.asarray(bg_rgb, dtype=np.float32)
    axis = bg - bg.mean()
    norm = float(np.linalg.norm(axis))
    if norm < 24:
        # 灰阶幕布没有稳定色相，按 RGB 距离估算覆盖率。
        weight = 1 - np.linalg.norm(rgb - bg, axis=2) / 80
    else:
        axis /= norm
        tangent = np.cross(axis, np.full(3, 1 / np.sqrt(3), dtype=np.float32))
        weight = (rgb @ axis - np.abs(rgb @ tangent) / np.float32(np.sqrt(3))) / norm
        # 限制同色深色阴影被当成纯背景的程度。
        weight = np.minimum(weight, (rgb.max(axis=2) + 12) / bg.max())

    coverage = np.clip(weight, 0, 1)
    alpha = np.clip((1 - coverage - choke) / (0.96 - choke), 0, 1)
    if protect_interior_color:
        protected = _interior_details(alpha < 0.98, interior_hole_min_area)
        alpha[protected] = 1
        coverage[protected] = 0

    # 保留原有孤立前景去噪，微型素材按面积降低门槛。
    _, labels, stats, _ = cv2.connectedComponentsWithStats((alpha > 8 / 255).astype(np.uint8))
    keep = stats[:, cv2.CC_STAT_AREA] >= min(120, max(1, alpha.size // 500))
    keep[0] = False
    alpha[~keep[labels]] = 0

    # 使用收边前的覆盖率反解前景，避免 choke 引入互补色边缘。
    coverage[alpha == 1] = 0
    fg = (rgb - coverage[..., None] * bg) / np.maximum(1 - coverage[..., None], 0.01)
    np.clip(fg, 0, 255, out=fg)
    if norm >= 24 and despill_strength:
        edge = (alpha > 0) & (alpha < 1)
        pixels = fg[edge]
        spill = np.maximum(pixels @ axis, 0)
        fg[edge] = pixels - despill_strength * spill[:, None] * axis
    fg[alpha == 0] = 0
    return Image.fromarray(np.rint(np.dstack((fg, alpha * 255))).clip(0, 255).astype(np.uint8))


def normalize_frames_to_square(
    frames: List[Image.Image],
    square_size: int = 600,
    pad_ratio: float = 0.04,
    is_peek_bottom: bool = False,
    is_side_peek: bool = False,
    stem: str = "",
    override_ratio: float = 0.0,
    foot_baseline_y: Optional[int] = None,
    scale_factor: float = 1.0,
    anchor: Optional[str] = None,
    offset_x_px: int = 0,
    output=None, preview_index=None,
) -> Tuple[List[Image.Image], float, Dict[str, object]]:
    """
    扫描全局联合包围盒裁切无用幕布，按动作黄金占比高清缩放至 square_size x square_size，
    按脚底或指定锚点对齐。未传 anchor 时保留旧 ID 的裁切规则。
    """
    square_size = (square_size // 2) * 2
    min_x, min_y, max_x, max_y = 10**9, 10**9, 0, 0
    found = False
    for frm in frames:
        alpha = np.array(frm.getchannel("A"), dtype=np.uint8)
        ys, xs = np.where(alpha >= 24)
        if len(xs) > 0:
            found = True
            min_x, max_x = min(min_x, int(xs.min())), max(max_x, int(xs.max()) + 1)
            min_y, max_y = min(min_y, int(ys.min())), max(max_y, int(ys.max()) + 1)

    if anchor is not None:
        is_side_peek = anchor in ("left_edge", "right_edge")
        is_peek_bottom = anchor == "bottom_edge"
    default_ratio = 0.86 if is_peek_bottom else (0.84 if is_side_peek else (1.0 - pad_ratio * 2))
    fill_ratio = override_ratio if override_ratio > 0.0 else POSE_BOX_RATIO.get(stem, default_ratio)

    if not found:
        if output is not None:
            raise RuntimeError("未检测到有效主体，请检查幕布颜色")
        return (
            [frm.resize((square_size, square_size), Image.Resampling.LANCZOS) for frm in frames],
            fill_ratio,
            {"dst_w": square_size, "dst_h": square_size, "paste_x": 0, "paste_y": 0, "foot_y": square_size},
        )

    union = [min_x, min_y, max_x, max_y]
    if anchor is None and is_side_peek and (max_x - min_x) > 20:
        min_x += 2

    crop_w, crop_h = max(2, max_x - min_x), max(2, max_y - min_y)
    margin = 0 if (is_peek_bottom or is_side_peek) else int(round(square_size * pad_ratio))
    usable = max(32, int(round(square_size * fill_ratio)))
    scale = scale_factor * min(usable / float(crop_w), usable / float(crop_h))
    dst_w, dst_h = max(2, int(round(crop_w * scale))), max(2, int(round(crop_h * scale)))

    if is_side_peek:
        paste_x = square_size - dst_w if anchor == "right_edge" else 0
        paste_y = (foot_baseline_y - dst_h if anchor is not None and foot_baseline_y is not None
                   else int(round((square_size - dst_h) * 0.55)))
    else:
        paste_x = (square_size - dst_w) // 2 + offset_x_px
        baseline = square_size - margin if (foot_baseline_y is None or is_peek_bottom) else foot_baseline_y
        paste_y = baseline - dst_h

    out_frames = [] if output is None else output
    selected = frames if preview_index is None else [frames[max(0, min(preview_index, len(frames)-1))]]
    for frm in selected:
        cropped = frm.crop((min_x, min_y, max_x, max_y)).resize((dst_w, dst_h), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (square_size, square_size), (0, 0, 0, 0))
        canvas.paste(cropped, (paste_x, paste_y))
        out_frames.append(canvas)

    layout_info = {
        "union_bbox": union,
        "source_crop": [min_x, min_y, max_x, max_y],
        "clipped_px": [max(0,-paste_x), max(0,-paste_y),
                       max(0,paste_x+dst_w-square_size), max(0,paste_y+dst_h-square_size)],
        "dst_w": dst_w,
        "dst_h": dst_h,
        "paste_x": paste_x,
        "paste_y": paste_y,
        "foot_y": paste_y + dst_h,
    }
    return out_frames, fill_ratio, layout_info
