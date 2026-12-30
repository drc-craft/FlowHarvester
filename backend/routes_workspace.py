"""配置、监听、清单与动作队列。媒体路由共享这里的工作台实例。"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Optional, Literal

from fastapi import APIRouter, HTTPException, Query

from . import manifest, outputs
from .chroma import POSE_BOX_RATIO
from .media_probe import check_ffmpeg
from .models import (
    ActiveSlot, ConfigPatch, CreatePoseRequest, CreateSkinRequest,
    Genes, GlobalPatch, PoseTask, UpdatePoseRequest,
)
from .paths import contained, redirected
from .prompts import supplement
from .safe_files import TargetBusy
from .storage import StorageManager, sanitize_id
from .watcher import DownloadWatcherService, EventBus

router = APIRouter()
storage = StorageManager()
event_bus = EventBus()
watcher = DownloadWatcherService(storage, event_bus)


@router.patch("/api/skins/{skin_id}/manifest")
def update_globals(skin_id: str, req: GlobalPatch):
    try:
        skin = manifest.edit(storage, skin_id, req.model_dump(exclude_none=True))
        return {"name": skin.name}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


def revision(skin_id: str):
    path = manifest.path_for(storage.get_config().mochidesk_dir, skin_id)
    return {"revision": str(path.stat().st_mtime_ns) if path.exists() else ""}


# ==================== 全局配置与监听状态 ====================

def public_config(value):
    if isinstance(value, list):
        return [public_config(item) for item in value]
    if isinstance(value, dict):
        return {k: public_config(v) for k, v in value.items()
                if k.lower() != "key" and not k.lower().replace("_", "").replace("-", "").endswith(
                    ("apikey", "aikey", "token", "password", "secret", "authorization"))}
    return value


def valid_root(root):
    skins = root / "skins"
    if not root.is_dir() or redirected(skins):
        return False
    if skins.exists():
        return skins.is_dir()
    return root.name.lower() == "com.mochidesk.app" or (root / "src-tauri").is_dir()


def installed_root():
    base = os.getenv("APPDATA")
    if base and not os.getenv("MOCHIDESK_DIR"):
        root = Path(base) / "com.mochidesk.app"
        if root.is_absolute() and valid_root(root):
            return str(root)
    return None


@router.get("/api/config")
async def get_config():
    cfg = storage.get_config()
    return {
        "api_version": 15,
        "pose_box_ratio": POSE_BOX_RATIO,
        "installed_root": installed_root(),
        "config": public_config(cfg.model_dump()),
        "ffmpeg": check_ffmpeg(cfg.ffmpeg_path),
        "watcher": watcher.status(),
        "workspace_abs": str(storage.resolve_workspace_dir(cfg)),
    }


@router.patch("/api/config")
async def patch_config(changes: ConfigPatch):
    return _apply_settings(changes.model_dump(exclude_unset=True, exclude_none=True))


def _apply_settings(fields):
    if public_config(fields) != fields:
        raise HTTPException(400, "请使用独立凭据设置")
    if "mochidesk_dir" in fields and fields["mochidesk_dir"] != storage.get_config().mochidesk_dir:
        if os.getenv("MOCHIDESK_DIR"):
            raise HTTPException(400, "MOCHIDESK_DIR 已指定目录，请先取消环境变量覆盖")
        base = Path(os.path.expandvars(fields["mochidesk_dir"]))
        root = base.parent if base.name.lower() == "skins" else base
        if not valid_root(root):
            raise HTTPException(400, "请选择 MochiDesk 项目、安装版应用目录或其 skins 子目录")
        fields["mochidesk_dir"] = str(root.resolve())
    saved = storage.patch_config(fields)
    watcher_st = watcher.sync_with_config()
    return {
        "config": public_config(saved.model_dump()),
        "ffmpeg": check_ffmpeg(saved.ffmpeg_path),
        "watcher": watcher_st,
        "workspace_abs": str(storage.resolve_workspace_dir(saved)),
    }


@router.post("/api/active-slot")
async def set_active_slot(slot: ActiveSlot):
    storage.patch_config({"active_slot": slot.model_dump()})
    event_bus.publish("slot_changed", slot.model_dump())
    return {"active_slot": slot.model_dump()}


@router.post("/api/watcher/toggle")
async def toggle_watcher(enabled: bool = Query(...)):
    storage.patch_config({"watcher_enabled": enabled})
    return watcher.sync_with_config()


@router.post("/api/watcher/scan-history")
async def scan_history():
    try:
        return await asyncio.to_thread(watcher.scan_history_fingerprints)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except TargetBusy:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ==================== 皮肤与动作队列管理 ====================

@router.get("/api/skins")
def list_skins():
    from .library import cards
    return {"skins": cards(storage)}


@router.post("/api/skins")
async def create_skin(req: CreateSkinRequest):
    try:
        skin = storage.create_skin(req.skin_id, req.name, req.description, req.package)
        return {"skin": skin.model_dump()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/api/skins/{skin_id}/templates/{package}")
def templates(skin_id: str, package: Literal["minimal", "full"]):
    with storage.editing_skin(skin_id) as skin:
        before = len(skin.poses)
        supplement(skin, package)
        return {"added": len(skin.poses) - before}


@router.patch("/api/skins/{skin_id}/prompts")
def batch_prompts(skin_id: str, changes: dict[str, dict[str, str]]):
    with storage.editing_skin(skin_id) as skin:
        poses = {p.pose_id: p for p in skin.poses}
        for pid, fields in changes.items():
            pose = poses.get(pid)
            if not pose:
                raise HTTPException(409, "动作已变化，请刷新")
            for key, value in fields.items():
                if key in ("step1_prompt", "step2_prompt"):
                    if getattr(pose, key).strip() or getattr(pose, key[:5] + "_locked"):
                        raise HTTPException(409, "原文已更新或锁定，请刷新后重试")
                elif key not in ("composition", "motion"):
                    raise HTTPException(422, "配方字段无效")
                setattr(pose, key, value)
    return {"saved": len(changes)}


@router.patch("/api/skins/{skin_id}/genes")
def genes(skin_id: str, req: Genes):
    with storage.editing_skin(skin_id) as skin:
        skin.genes = skin.genes.model_copy(update=req.model_dump(exclude_unset=True))
        return skin.genes


def _default_pose_asset(skin_id: str) -> tuple[str, Optional[Path]]:
    root = (Path(storage.get_config().mochidesk_dir) / "skins" / skin_id).resolve()
    try:
        manifest = json.loads((root / "skin.json").read_text(encoding="utf-8-sig"))
        pose_id = manifest.get("defaultPose") or "idle_calm"
        video = manifest.get("poses", {}).get(pose_id, {}).get("video")
        if isinstance(video, str):
            path = (root / video).resolve()
            if path.is_relative_to(root) and path.suffix.lower() == ".webm" and path.is_file():
                return pose_id, path
        return pose_id, None
    except (OSError, ValueError, TypeError, AttributeError):
        return "idle_calm", None


def _ghost_url(skin):
    ws_root = storage.resolve_workspace_dir()
    if skin.reference_ghost_path:
        gp = Path(skin.reference_ghost_path)
        if (contained(ws_root / skin.skin_id, gp) and gp.is_file()
                and gp.suffix.lower() in {".png", ".webp", ".jpg", ".jpeg"}):
            rel = gp.resolve().relative_to(ws_root).as_posix()
            return f"/workspace/{rel}?t={int(gp.stat().st_mtime * 1000)}"
    return None


def _pose_media(skin_id, pose_id):
    folder = storage.get_pose_dirs(skin_id, pose_id, False)["processed"]
    return {"assets": storage.list_pose_assets(skin_id, pose_id),
            "pending": bool(outputs.pending_job(folder))}


@router.get("/api/skins/{skin_id}/poses/{pose_id}/media")
def pose_media(skin_id: str, pose_id: str):
    """后台归档及编码事件仅重新枚举受影响动作。"""
    skin = storage.get_skin(skin_id)
    pose = next((p for p in skin.poses if p.pose_id == pose_id), None) if skin else None
    if not pose:
        raise HTTPException(404, "动作不存在")
    return {**_pose_media(skin_id, pose_id),
            **pose.model_dump(include={"selected_image", "selected_video", "chroma_override", "layout_mode",
                                   "image_confirmed", "video_confirmed"}),
            "reference_ghost_url": _ghost_url(skin)}


@router.get("/api/skins/{skin_id}")
def get_skin_detail(skin_id: str):
    stamp = revision(skin_id)
    skin = storage.get_skin(skin_id)
    if not skin:
        raise HTTPException(status_code=404, detail="皮肤不存在")

    default_pose, default_video_path = _default_pose_asset(skin.skin_id)
    default_video_url = (f"/api/skins/{skin_id}/default-video?t={default_video_path.stat().st_mtime_ns}"
                         if default_video_path else None)
    doc = manifest.load(manifest.path_for(storage.get_config().mochidesk_dir, skin_id))
    poses_with_assets = []
    for pose in skin.poses:
        pdict = pose.model_dump()
        pdict.update(_pose_media(skin_id, pose.pose_id))
        pdict["published"] = doc is not None and pose.pose_id in doc.get("poses", {})
        poses_with_assets.append(pdict)

    return {
        "skin": {
            **skin.model_dump(exclude={"poses"}),
            "reference_ghost_url": _ghost_url(skin),
            "defaultPose": default_pose,
            "default_zones": manifest.read_zones(((doc or manifest.initial(skin)).get("interaction") or {})),
            "manifest": doc or manifest.initial(skin),
            **stamp,
            "default_video_url": default_video_url,
            "poses": poses_with_assets,
        }
    }


@router.post("/api/skins/{skin_id}/poses")
async def create_pose(skin_id: str, req: CreatePoseRequest):
    with storage.editing_skin(skin_id) as skin:
        try:
            pid = sanitize_id(req.pose_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        if any(p.pose_id == pid for p in skin.poses):
            raise HTTPException(status_code=400, detail=f"动作 '{pid}' 已存在")

        pose = PoseTask(
            pose_id=pid,
            title=req.title.strip() or pid,
            category=req.category,
            description=req.description.strip(),
            step1_prompt=req.step1_prompt,
            step2_prompt=req.step2_prompt,
            loop=req.loop,
            tags=manifest.tags_for(manifest.CATEGORY[req.category[:2]], req.tags),
            layout_mode="anchor", anchor=req.anchor, menuVisible=req.menuVisible, slots=req.slots,
        )
        skin.poses.append(pose)
    return {"pose": pose.model_dump()}


@router.put("/api/skins/{skin_id}/poses/{pose_id}")
def update_pose(skin_id: str, pose_id: str, req: UpdatePoseRequest):
    try:
        fields = {k: v for k, v in req if v is not None}
        if req.zone_draft is not None:
            fields["zone_draft"] = req.zone_draft.model_dump()
        pose = manifest.edit(storage, skin_id, fields, pose_id)
        return {"pose": pose.model_dump()}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.delete("/api/skins/{skin_id}/poses/{pose_id}")
async def delete_pose(skin_id: str, pose_id: str):
    with storage.editing_skin(skin_id) as skin:
        before = len(skin.poses)
        skin.poses = [p for p in skin.poses if p.pose_id != pose_id]
        if len(skin.poses) == before:
            raise HTTPException(status_code=404, detail="动作不存在")
    return {"deleted": pose_id}
