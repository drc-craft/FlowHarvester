"""角色库与手动导入。所有删除目标先校验，再在各自的卷上改名隔离。"""
import os
import re
import shutil
from pathlib import Path, PureWindowsPath
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, UploadFile
from pydantic import BaseModel, StrictBool

from . import manifest, storage as files
from .jobs import queue
from .paths import redirected
from .routes_workspace import storage, watcher, event_bus, _default_pose_asset
from .safe_files import atomic_output, retry, write_json

router = APIRouter()


def child(root, *parts):
    path = root.resolve()
    for part in parts:
        if not isinstance(part, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", part) or PureWindowsPath(part).is_reserved():
            raise HTTPException(400, "无效目录名")
        path /= part
        if redirected(path):
            raise HTTPException(400, "目录重定向，操作已取消")
    return path


def size_of(folder):
    if not folder.exists():
        return 0
    total = 0
    for entry in folder.iterdir():
        if redirected(entry):
            continue
        total += size_of(entry) if entry.is_dir() else entry.stat().st_size
    return total


def cards(store):
    cfg = store.get_config()
    result = []
    for skin in store.list_skins():
        sid = skin.skin_id
        card = skin.model_dump()
        card.update(action_count=len(skin.poses), published_count=0, workspace_bytes=None, thumbnail=None)
        result.append(card)
        try:
            folder = child(store.resolve_workspace_dir(cfg), sid)
            root = child(Path(cfg.mochidesk_dir), "skins", sid)
            doc = manifest.load(root / "skin.json") or {}
            card["published_count"] = len(doc.get("poses", {}))
            pid, video = _default_pose_asset(sid)
            if not doc and skin.poses:
                pid = skin.poses[0].pose_id
            preview = child(folder, pid, "processed") / f"{pid}_preview.png"
            if preview.is_file() and not redirected(preview):
                card["thumbnail"] = f"/workspace/{sid}/{pid}/processed/{preview.name}?v={preview.stat().st_mtime_ns}"
            elif video:
                card["thumbnail"] = f"/api/skins/{sid}/default-video?v={video.stat().st_mtime_ns}"
            card["workspace_bytes"] = size_of(folder)
        except (HTTPException, OSError, ValueError):
            card["warning"] = "目录或默认动作异常，请检查"
    return result


@router.post("/api/skins/{skin_id}/open-folder")
def open_folder(skin_id: str):
    with manifest.LOCK:
        folder = child(storage.resolve_workspace_dir(), skin_id)
        if not storage.get_skin(skin_id):
            raise HTTPException(404, "角色不存在")
        if not hasattr(os, "startfile"):
            raise HTTPException(400, "仅支持 Windows 资源管理器")
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(folder)
    return {"opened": True}


class Removal(BaseModel):
    confirm_id: str
    delete_workspace: StrictBool = True
    delete_published: StrictBool = False


def isolate(sid, req, cfg):
    ws = storage.resolve_workspace_dir(cfg).resolve()
    mochi = Path(cfg.mochidesk_dir).resolve()
    local = child(ws, sid)
    published = child(mochi, "skins", sid)
    task = storage._skin_file_path(sid)
    targets = []
    if req.delete_workspace:
        targets.append(local)
    if req.delete_published:
        if published.exists() and not (published / "skin.json").is_file():
            raise HTTPException(400, "找不到对应皮肤清单，已保留目录")
        targets.append(published)
    for path in targets:
        protected = [files.DATA_DIR.resolve(), Path(cfg.watch_dir).resolve(),
                     mochi / "skins" if path == local else ws]
        if (any(path.is_relative_to(p) or p.is_relative_to(path) for p in protected)
                or files.BASE_DIR.resolve().is_relative_to(path)
                or (path.exists() and not path.is_dir())):
            raise HTTPException(400, "目录重叠或异常，不能安全删除")
    if redirected(task) or (task.exists() and not task.is_file()):
        raise HTTPException(400, "任务文件异常")
    targets.append(task)
    moved = []
    try:
        for path in targets:
            if path.exists():
                tmp = path.with_name(".removing-" + uuid4().hex)
                retry(lambda: path.rename(tmp), path)
                moved.append((path, tmp))
        write_json(storage.removed_marker(sid), {"skin_id": sid})
    except Exception:
        for original, tmp in reversed(moved):
            retry(lambda: tmp.rename(original), original)
        raise
    return moved


@router.delete("/api/skins/{skin_id}")
def delete_skin(skin_id: str, req: Removal):
    if req.confirm_id != skin_id:
        raise HTTPException(400, "确认 ID 不匹配")
    with files.PUBLISH_LOCK, files.ARCHIVE_LOCK, manifest.LOCK, queue.lock:
        if any(j["skin_id"] == skin_id and j["status"] in ("queued", "running") for j in queue.snapshot()):
            raise HTTPException(409, "角色仍有排队或正在运行的任务")
        cfg = storage.get_config()
        child(storage.resolve_workspace_dir(cfg), skin_id)
        child(Path(cfg.mochidesk_dir), "skins", skin_id)
        if not storage.get_skin(skin_id):
            raise HTTPException(404, "角色不存在")
        active = cfg.active_slot.skin_id == skin_id
        if active:
            storage.patch_config({"watcher_enabled": False, "active_slot": {"skin_id": "", "pose_id": ""}})
        try:
            moved = isolate(skin_id, req, cfg)
        except Exception:
            if active:
                storage.patch_config({"watcher_enabled": cfg.watcher_enabled, "active_slot": cfg.active_slot.model_dump()})
            raise
        queue.forget(skin_id)
    if active:
        event_bus.publish("watcher_status", watcher.sync_with_config())
        event_bus.publish("slot_changed", storage.get_config().active_slot.model_dump())
    leftovers = []
    for _, tmp in moved:
        try:
            if tmp.is_dir():
                shutil.rmtree(tmp)
            else:
                tmp.unlink()
        except OSError:
            leftovers.append(str(tmp))
    return {"deleted": skin_id, "leftovers": leftovers}


@router.post("/api/skins/{skin_id}/poses/{pose_id}/upload/{kind}")
def upload(skin_id: str, pose_id: str, kind: Literal["image", "video"], file: UploadFile, client: str = ""):
    name = file.filename or ""
    ext = Path(name).suffix.lower()
    allowed = files.IMAGE_EXTS if kind == "image" else files.VIDEO_EXTS
    if ext not in allowed or any(c in name for c in "/\\:\0") or file.size == 0:
        raise HTTPException(400, "文件为空、名称无效或扩展名不支持")
    with files.ARCHIVE_LOCK, manifest.LOCK:
        root = storage.resolve_workspace_dir()
        for sub in ("step1_images", "step2_videos", "processed"):
            child(root, skin_id, pose_id, sub)
        skin = storage.get_skin(skin_id)
        if not skin or not any(p.pose_id == pose_id for p in skin.poses):
            raise HTTPException(404, "角色或动作不存在")
        dest = storage.next_asset_path(skin_id, pose_id, kind, ext)
        with atomic_output(dest) as tmp, tmp.open("xb") as stream:
            shutil.copyfileobj(file.file, stream)
            if not stream.tell():
                raise HTTPException(400, "上传文件为空")
        if kind == "video":
            manifest.edit(storage, skin_id, {"selected_video": dest.name}, pose_id)
    event_bus.publish("media_updated", {"skin_id": skin_id, "pose_id": pose_id, "client": client})
    return {"filename": dest.name}


@router.get("/api/library/removed")
def removed():
    return sorted(p.stem[len(".removed-"):] for p in files.DATA_DIR.glob(".removed-*.json")
                  if not redirected(p) and not storage._skin_file_path(p.stem[len(".removed-"):]).exists())


@router.post("/api/skins/{skin_id}/restore")
def restore(skin_id: str):
    with files.PUBLISH_LOCK, manifest.LOCK:
        root = Path(storage.get_config().mochidesk_dir)
        child(root, "skins", skin_id)
        marker = storage.removed_marker(skin_id)
        if redirected(marker) or not marker.is_file() or storage._skin_file_path(skin_id).exists():
            raise HTTPException(404, "未找到移除记录")
        try:
            doc = manifest.load(manifest.path_for(root, skin_id))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        if not doc:
            raise HTTPException(404, "当前目录没有保留的成品，可直接新建同 ID 角色")
        retry(marker.unlink, marker)
        return {"restored": skin_id}
