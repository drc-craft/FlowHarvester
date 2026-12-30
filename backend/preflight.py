"""底图分析只读。浏览器回传的纯色画布校验后另存。"""
import base64
import io
from pathlib import Path

import numpy as np
from fastapi import HTTPException
from PIL import Image, ImageOps

from .chroma import sample_screen_bg, chroma_unmix_rgba, _hex_to_rgb_array
from .safe_files import atomic_output
from .storage import ARCHIVE_LOCK, IMAGE_EXTS


def analyze(path, params, anchor):
    with Image.open(io.BytesIO(path.read_bytes())) as src:
        if src.width * src.height > 16_000_000:
            raise ValueError("图片超过 1600 万像素，请先缩小")
        source = ImageOps.exif_transpose(src)
        source.thumbnail((2560, 1440))
        rgb = np.asarray(source.convert("RGB"))
    bg = _hex_to_rgb_array(params.key_color)
    if params.auto_sample_bg:
        bg = sample_screen_bg(rgb, bg)
    cut = chroma_unmix_rgba(rgb, bg, params.choke, params.despill_strength,
                            params.protect_interior_color, params.interior_hole_min_area)
    box = cut.getchannel("A").point(lambda a: 255 if a >= 24 else 0).getbbox()
    if not box:
        raise ValueError("未检测到主体，请检查幕布颜色")
    edges = {"top":rgb[0], "bottom_edge":rgb[-1], "left_edge":rgb[:,0], "right_edge":rgb[:,-1]}
    border = np.concatenate([v for k,v in edges.items() if k != anchor])
    noise = float(np.mean(np.max(np.abs(border - bg), axis=1) > 25))
    stream = io.BytesIO()
    cut.crop(box).save(stream, "PNG")
    return dict(width=cut.width, height=cut.height, box=box, anchor=anchor,
                noise=noise, color="#" + bytes(bg.astype("uint8")).hex(),
                cut="data:image/png;base64," + base64.b64encode(stream.getvalue()).decode())


def validate_pose(store, sid, pid):
    skin = store.get_skin(sid)
    pose = next((p for p in skin.poses if p.pose_id == pid), None) if skin else None
    if not pose or Path(pid).name != pid or pid in (".", ".."):
        raise HTTPException(404, "找不到动作")
    root = store.get_pose_dirs(sid, pid, False)["step1_images"]
    if not root.resolve().is_relative_to(store.resolve_workspace_dir().resolve()):
        raise HTTPException(400, "无效素材目录")
    return pose, root


def inspect_image(store, sid, pid, filename):
    pose, root = validate_pose(store, sid, pid)
    path = (root / filename).resolve()
    if (path.parent != root.resolve() or path.name != filename
            or path.suffix.lower() not in IMAGE_EXTS or not path.is_file()):
        raise HTTPException(404, "无效底图")
    return analyze(path, pose.chroma_override or store.get_config().default_chroma, pose.anchor)


def save_canvas(store, sid, pid, stream):
    validate_pose(store, sid, pid)
    with Image.open(stream, formats=["PNG"]) as image:
        if image.size != (1920, 1080):
            raise ValueError("需要 1920 × 1080 PNG")
        canvas = image.convert("RGB")
    with ARCHIVE_LOCK:
        dest = store.next_asset_path(sid, pid, "image", ".png")
        with atomic_output(dest) as tmp:
            canvas.save(tmp)
    return dest.name
