"""Read-only sticker catalog and a single bounded conversion slot."""
import io
import json
import re
import shutil
import tempfile
import threading
import zipfile
from contextlib import nullcontext
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from . import manifest
from .paths import contained, redirected
from .routes_workspace import storage
from .sticker_codec import MIB, StickerError, render

router = APIRouter(prefix="/api/skins/{skin_id}/stickers")
slot = threading.Lock()
MAX_BATCH = 24
MAX_BYTES = 32 * MIB
SIZES = {"gif": (240, 300), "webm": (512,), "webp": (360, 512)}


class Export(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    poses: list[str] = Field(min_length=1, max_length=MAX_BATCH)
    format: Literal["gif", "webm", "webp"] = "gif"
    size: int | None = None
    tight: bool = True
    white: bool = False


def validate(value):
    if (not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", value)
            or re.fullmatch(r"(?i:con|prn|aux|nul|com[0-9]|lpt[0-9])", value)):
        raise HTTPException(400, "无效角色或动作 ID")


def catalog(sid):
    validate(sid)
    try:
        skin = storage.get_skin(sid)
        if not skin:
            raise HTTPException(404, "未找到角色")
        target = manifest.path_for(storage.get_config().mochidesk_dir, sid)
        entries = (manifest.load(target) or {}).get("poses", {})
        result = {}
        for pose in skin.poses:
            pid = pose.pose_id
            validate(pid)
            folder = storage.get_pose_dirs(sid, pid, create=False)["processed"]
            path = folder / (pid + ".webm")
            if redirected(path):
                raise HTTPException(400, "禁止重定向媒体")
            published = not path.exists()
            if published:
                entry = entries.get(pid, {})
                if not manifest.video_entry(entry):
                    continue
                name = entry.get("video", f"anims/{pid}.webm")
                if not isinstance(name, str) or not re.fullmatch(r"anims/[A-Za-z0-9_-]+\.webm", name):
                    continue
                path = target.parent / name
                validate(path.stem)
                if not contained(target.parent, path):
                    raise HTTPException(400, "禁止重定向媒体")
            if path.is_file() and path.stat().st_size:
                result[pid] = (pose.title, path, published)
        return result
    except (ValueError, OSError) as exc:
        raise HTTPException(400, "无法安全读取角色或媒体目录") from exc


@router.get("")
def listing(skin_id: str):
    return {"max": MAX_BATCH, "items": [
        dict(id=pid, title=title, published=published)
        for pid, (title, _, published) in catalog(skin_id).items()]}


@router.post("")
def export(skin_id: str, req: Export):
    validate(skin_id)
    for pid in req.poses:
        validate(pid)
    fmt = req.format
    size = req.size if req.size is not None else SIZES[fmt][0]
    if (len(set(p.lower() for p in req.poses)) != len(req.poses)
            or size not in SIZES[fmt] or (req.white and fmt != "gif")):
        raise HTTPException(400, "重复动作或不支持的导出选项")
    if not slot.acquire(blocking=False):
        raise HTTPException(429, "正在生成另一份表情，请稍后重试")
    try:
        sources = catalog(skin_id)
        if any(p not in sources for p in req.poses):
            raise HTTPException(404, "动作没有可用的透明 WebM")
        exe = shutil.which(storage.get_config().ffmpeg_path.strip() or "ffmpeg")
        if not exe:
            raise HTTPException(422, "未找到 FFmpeg，请检查设置中的路径")
        exe = str(Path(exe).resolve())
        batch = len(req.poses) > 1
        report = []
        buf = io.BytesIO()
        with (zipfile.ZipFile(buf, "w") if batch else nullcontext()) as archive:
            for pid in req.poses:
                try:
                    with tempfile.TemporaryDirectory(prefix="fh-sticker-") as tmp:
                        data, info = render(exe, sources[pid][1], Path(tmp), fmt, size, req.tight, req.white)
                except StickerError as exc:
                    raise StickerError(f"{pid} · {exc}") from exc
                report.append(info)
                if batch:
                    if buf.tell() + len(data) > MAX_BYTES:
                        raise StickerError("打包超过 32 MiB，请减少动作数量")
                    archive.writestr(pid + "." + fmt, data)
        if batch:
            data = buf.getvalue()
            if len(data) > MAX_BYTES:
                raise StickerError("打包超过 32 MiB，请减少动作数量")
        name = skin_id + ("-" + fmt + ".zip" if batch else "-" + req.poses[0] + "." + fmt)
        mime = "application/zip" if batch else ("video/webm" if fmt == "webm" else "image/" + fmt)
        return Response(data, media_type=mime, headers={
            "Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="{name}"',
            "X-Sticker-Report": json.dumps(report, separators=(",", ":"))})
    except StickerError as exc:
        raise HTTPException(422, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(422, "无法读写临时媒体，请检查磁盘空间和源文件") from exc
    finally:
        slot.release()
