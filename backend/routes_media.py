"""素材服务与短句柄快照、虚影、转码及独立快速发布。"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response

from . import manifest, outputs, preflight
from .paths import contained
from .jobs import queue, encode_guard
from .media_probe import extract_video_frame_png
from .models import PublishRequest, TranscodeRequest
from .processor import fast_preview_frame, preview_frame, transcode_pose_video
from .publisher import publish_existing, publish_all
from .routes_workspace import _default_pose_asset, event_bus, storage
from .safe_files import TargetBusy, atomic_output

router = APIRouter()


@router.get("/workspace/{asset_path:path}")
async def serve_workspace_asset(asset_path: str):
    """安全提供 workspace 目录下的素材文件，支持用户运行时动态修改 workspace_dir"""
    ws_root = storage.resolve_workspace_dir()
    target = (ws_root / asset_path).resolve()
    try:
        target.relative_to(ws_root)
    except ValueError:
        raise HTTPException(status_code=403, detail="禁止访问工作区外路径")
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    if target.suffix.lower() in {".webm", ".png"}:
        return await snapshot(target)
    return FileResponse(target)


async def snapshot(path):
    # Close the file before handing the response to a slow or paused browser.
    media = "video/webm" if path.suffix.lower() == ".webm" else "image/png"
    return Response(await asyncio.to_thread(path.read_bytes), media_type=media)


@router.get("/api/skins/{skin_id}/poses/{pose_id}/published/{kind}")
async def published_media(skin_id: str, pose_id: str, kind: str):
    path = manifest.published_pair(storage.get_config().mochidesk_dir, skin_id, pose_id).get(kind)
    if not path:
        raise HTTPException(404, "未找到已发布媒体对")
    return await snapshot(path)


@router.post("/api/skins/{skin_id}/poses/{pose_id}/retry")
def retry_install(skin_id: str, pose_id: str):
    skin = storage.get_skin(skin_id)
    if not skin or not any(p.pose_id == pose_id for p in skin.poses):
        raise HTTPException(404, "未找到动作")
    folder = storage.get_pose_dirs(skin_id, pose_id, create=False)["processed"]
    if not outputs.pending_job(folder):
        raise HTTPException(400, "没有待安装的完整转码批次，请刷新工作台检查产物")
    outputs.install(folder, pose_id)
    return {"ok": True}


@router.get("/api/skins/{skin_id}/default-video")
async def default_video(skin_id: str):
    skin = storage.get_skin(skin_id)
    if skin:
        _, path = _default_pose_asset(skin.skin_id)
        if path:
            return await snapshot(path)
    raise HTTPException(status_code=404, detail="默认动作视频不存在")


# ==================== 基准站姿虚影（Reference Ghost） ====================

@router.post("/api/skins/{skin_id}/ghost-upload")
async def upload_skin_ghost(skin_id: str, file: UploadFile = File(...)):
    skin = storage.get_skin(skin_id)
    if not skin:
        raise HTTPException(status_code=404, detail="皮肤不存在")
    ext = Path(file.filename or "ghost.png").suffix.lower() or ".png"
    if ext not in {".png", ".webp", ".jpg", ".jpeg"}:
        raise HTTPException(status_code=400, detail="仅支持 PNG / WEBP / JPG 图片作为基准虚影")

    ws_root = storage.resolve_workspace_dir()
    ghost_dir = ws_root / skin_id / "_reference"
    if not contained(ws_root, ghost_dir):
        raise HTTPException(403, "虚影目录异常")
    ghost_dir.mkdir(parents=True, exist_ok=True)
    ghost_path = ghost_dir / f"reference_ghost{ext}"
    content = await file.read()
    with atomic_output(ghost_path) as tmp:
        tmp.write_bytes(content)

    with storage.editing_skin(skin_id) as latest:
        latest.reference_ghost_path = str(ghost_path)
    rel = ghost_path.relative_to(ws_root).as_posix()
    return {"reference_ghost_url": f"/workspace/{rel}?t={int(ghost_path.stat().st_mtime * 1000)}"}


@router.post("/api/skins/{skin_id}/ghost-from-pose/{pose_id}")
async def set_ghost_from_pose(skin_id: str, pose_id: str):
    """直接指定某个动作已抠像的透明帧作为该皮肤的基准站姿虚影"""
    skin = storage.get_skin(skin_id)
    if not skin:
        raise HTTPException(status_code=404, detail="皮肤不存在")
    dirs = storage.get_pose_dirs(skin_id, pose_id, create=False)
    preview_file = dirs["processed"] / f"{pose_id}_preview.png"
    if not contained(dirs["processed"], preview_file) or not preview_file.is_file():
        raise HTTPException(status_code=400, detail=f"动作 {pose_id} 尚未转码生成透明预览帧")

    with storage.editing_skin(skin_id) as latest:
        latest.reference_ghost_path = str(preview_file)
    ws_root = storage.resolve_workspace_dir()
    rel = preview_file.resolve().relative_to(ws_root).as_posix()
    return {"reference_ghost_url": f"/workspace/{rel}?t={int(preview_file.stat().st_mtime * 1000)}"}


@router.get("/api/skins/{skin_id}/ghost-image")
async def get_ghost_image(skin_id: str):
    skin = storage.get_skin(skin_id)
    if not skin or not skin.reference_ghost_path:
        raise HTTPException(status_code=404, detail="未设置基准虚影")
    gp = Path(skin.reference_ghost_path)
    if (gp.suffix.lower() not in {".png", ".webp", ".jpg", ".jpeg"}
            or not contained(storage.resolve_workspace_dir() / skin_id, gp)):
        raise HTTPException(403, "虚影不在角色工作区")
    if not gp.is_file():
        raise HTTPException(404, detail="基准虚影文件已丢失")
    return await snapshot(gp) if gp.suffix.lower() == ".png" else FileResponse(gp)


# ==================== 素材操作、吸管截帧、FFmpeg 转码与发布 ====================

@router.post("/api/system/reveal")
async def reveal_in_explorer(payload: dict):
    """在 Windows 资源管理器中定位并选中指定文件"""
    raw_path = str(payload.get("path", "")).strip()
    if not raw_path:
        raise HTTPException(status_code=400, detail="缺少文件路径")
    path = Path(raw_path)
    roots = (storage.resolve_workspace_dir(), Path(storage.get_config().mochidesk_dir) / "skins")
    if not path.is_absolute() or not any(contained(root, path) for root in roots):
        raise HTTPException(403, "仅能定位工作区或皮肤目录内的文件")
    target = path.resolve()
    if not target.exists():
        raise HTTPException(status_code=404, detail="文件不存在")
    if sys.platform.startswith("win"):
        subprocess.Popen(["explorer", "/select,", str(target)])
    return {"ok": True}


@router.get("/api/skins/{skin_id}/poses/{pose_id}/raw-frame")
async def get_raw_video_frame(
    skin_id: str,
    pose_id: str,
    video: str = Query(...),
    t: float = Query(0.2, ge=0.0, le=120.0),
):
    """抽取原视频指定时间点的 PNG 帧供前端吸管取色"""
    cfg = storage.get_config()
    dirs = storage.get_pose_dirs(skin_id, pose_id, create=False)
    video_path = dirs["step2_videos"] / Path(video).name
    if not contained(dirs["step2_videos"], video_path) or not video_path.is_file():
        raise HTTPException(403, "视频不在动作目录")
    try:
        png_bytes = await asyncio.to_thread(extract_video_frame_png, cfg.ffmpeg_path, video_path, t)
        return Response(content=png_bytes, media_type="image/png")
    except TargetBusy:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


def _selected_source(skin_id, pose_id, filename):
    skin = storage.get_skin(skin_id)
    pose = next((p for p in skin.poses if p.pose_id == pose_id), None) if skin else None
    if not pose or not filename or pose.selected_video != filename or Path(filename).name != filename:
        raise HTTPException(409, "请重新确认当前选片")
    folder = storage.get_pose_dirs(skin_id, pose_id, create=False)["step2_videos"].resolve()
    source = (folder / filename).resolve()
    if source.parent != folder or not source.is_relative_to(storage.resolve_workspace_dir()) or not source.is_file():
        raise HTTPException(404, "选中视频缺失")
    return pose, source


@router.get("/api/skins/{skin_id}/poses/{pose_id}/source-fps")
def source_fps(skin_id: str, pose_id: str, video: str):
    import cv2
    _, source = _selected_source(skin_id, pose_id, video)
    reader = cv2.VideoCapture(str(source))
    try:
        fps = reader.get(cv2.CAP_PROP_FPS)
        return {"fps": fps if 0 < fps < 1000 else None}
    finally:
        reader.release()


@router.post("/api/skins/{skin_id}/poses/{pose_id}/preview-frame")
async def stage_frame(skin_id: str, pose_id: str, req: TranscodeRequest,
                      t: Annotated[float, Query(ge=0, le=120)] = 0, fast: bool = Query(False)):
    pose, source = _selected_source(skin_id, pose_id, req.video_filename)
    cfg = storage.get_config()
    params = req.params or pose.chroma_override or cfg.default_chroma

    def render(progress):
        return preview_frame(cfg.ffmpeg_path, source, pose_id, params, pose.anchor,
                             req.layout_mode or pose.layout_mode, t, progress)

    try:
        if fast is True:
            result = await asyncio.to_thread(fast_preview_frame, cfg.ffmpeg_path, source, pose_id,
                                             params, pose.anchor, req.layout_mode or pose.layout_mode, t)
        else:
            _, future = queue.submit_current(storage, skin_id, pose_id, source.name, "preview", render)
            try:
                result = await asyncio.wrap_future(future)
            except asyncio.CancelledError:
                if future.cancelled():
                    raise HTTPException(409, "预览已被更新的请求替代")
                raise
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        raise HTTPException(422, "无法生成预览，请检查原素材和裁切区间") from exc
    return Response(result["png"], media_type="image/png",
                    headers={"Cache-Control": "no-store", "X-Layout": json.dumps(result["layout"])})


@router.post("/api/skins/{skin_id}/poses/{pose_id}/transcode")
async def transcode_pose(skin_id: str, pose_id: str, req: TranscodeRequest):
    cfg = storage.get_config()
    skin = storage.get_skin(skin_id)
    if not skin:
        raise HTTPException(status_code=404, detail="皮肤不存在")
    pose = next((p for p in skin.poses if p.pose_id == pose_id), None)
    if not pose:
        raise HTTPException(status_code=404, detail="动作不存在")

    dirs = storage.get_pose_dirs(skin_id, pose_id, create=True)
    video_name = req.video_filename or pose.selected_video
    if not video_name:
        videos = sorted([p.name for p in dirs["step2_videos"].iterdir() if p.is_file()])
        if not videos:
            raise HTTPException(status_code=400, detail="当前动作暂无可转码的 Step 2 视频")
        video_name = videos[-1]

    input_video = dirs["step2_videos"] / Path(video_name).name
    if not contained(dirs["step2_videos"], input_video) or not input_video.is_file():
        raise HTTPException(status_code=404, detail=f"视频文件不存在: {video_name}")

    params = req.params or pose.chroma_override or cfg.default_chroma
    fields = {"selected_video": input_video.name}
    if req.zone_draft is not None:
        fields["zone_draft"] = req.zone_draft.model_dump()
    if req.layout_mode:
        fields["layout_mode"] = req.layout_mode
    if req.save_as_override and req.params is not None:
        fields["chroma_override"] = params
    pose = manifest.edit(storage, skin_id, fields, pose_id)
    if req.params is None or req.save_as_override:
        params = pose.chroma_override or cfg.default_chroma

    if req.save_as_default and req.params is not None:
        storage.patch_config({"default_chroma": params.model_dump(exclude_unset=True)})

    check = encode_guard(storage, skin_id, pose, input_video, storage.get_config() if req.save_as_default else cfg)

    def encode(progress):
        check()
        return transcode_pose_video(cfg.ffmpeg_path, input_video, dirs["processed"], pose_id,
                                    params, anchor=pose.anchor, layout_mode=pose.layout_mode,
                                    progress=progress)

    first = True

    def notify(future):
        nonlocal first
        if not future.cancelled() and not future.exception():
            payload = {"skin_id": skin_id, "pose_id": pose_id}
            if first:
                payload["client"] = req.client
            event_bus.publish("media_updated", payload)
        first = False

    _, future = queue.submit_current(storage, skin_id, pose_id, input_video.name, "manual", encode, notify)
    try:
        result = await asyncio.shield(asyncio.wrap_future(future))
    except asyncio.CancelledError:
        if future.cancelled():
            raise HTTPException(400, "已取消排队")
        raise
    except TargetBusy:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    assets = storage.list_pose_assets(skin_id, pose_id)
    return {"result": result, "assets": assets}


@router.post("/api/skins/{skin_id}/poses/{pose_id}/publish")
async def publish_pose(skin_id: str, pose_id: str, req: PublishRequest):
    try:
        return await asyncio.to_thread(publish_existing, storage, skin_id, pose_id, req)
    except FileNotFoundError as exc:
        raise HTTPException(400, f"请先执行转码，{exc}") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/api/skins/{skin_id}/publish-all")
def batch_publish(skin_id: str, confirmed: bool = False, check_only: bool = False):
    try:
        return publish_all(storage, skin_id, confirmed, check_only)
    except LookupError as exc:
        raise HTTPException(404, str(exc))


@router.get("/api/skins/{skin_id}/poses/{pose_id}/preflight")
def check_image(skin_id: str, pose_id: str, filename: str):
    try:
        return preflight.inspect_image(storage, skin_id, pose_id, filename)
    except (OSError, ValueError) as exc:
        raise HTTPException(400, str(exc))


@router.post("/api/skins/{skin_id}/poses/{pose_id}/candidate")
def add_candidate(skin_id: str, pose_id: str, image: UploadFile):
    try:
        name = preflight.save_canvas(storage, skin_id, pose_id, image.file)
    except (OSError, ValueError) as exc:
        raise HTTPException(400, str(exc))
    event_bus.publish("media_updated", {"skin_id": skin_id, "pose_id": pose_id})
    return {"filename": name}


@router.get("/api/jobs")
def jobs():
    return {"jobs": queue.snapshot()}


@router.delete("/api/jobs/{ident}")
def cancel(ident: str):
    if not queue.cancel(ident):
        raise HTTPException(409, "只能取消等待中的任务")
    return {"cancelled": True}


@router.post("/api/jobs/{ident}/retry")
def retry_job(ident: str):
    new_id = queue.retry(ident)
    if not new_id:
        raise HTTPException(409, "只能重试失败或已取消的任务")
    return {"id": new_id}


@router.get("/api/chroma-presets")
def presets():
    return json.loads((Path(__file__).parents[1] / "presets/chroma.json").read_text("utf8"))
