"""Local alignment settings, read-only inspection and serial rebuilds."""
import hashlib
from collections import defaultdict
from threading import Lock
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .chroma import POSE_BOX_RATIO
from .jobs import queue
from .models import ChromaParams, ZoneDraft
from .processor import transcode_pose_video
from .routes_media import _selected_source
from .routes_workspace import event_bus, storage
from .safe_files import fingerprint

router = APIRouter(prefix="/api/skins/{skin_id}")
Group = Literal["stand", "rest", "float", "side", "bottom"]
_submit_lock = Lock()


class Guide(BaseModel):
    reference: str
    top: float = Field(ge=0, le=1)
    chin: float = Field(ge=0, le=1)
    foot: float = Field(ge=0, le=1)


class Wall(BaseModel):
    members: dict[str, Group]
    groups: dict[Group, Guide]


@router.patch("/alignment")
def save_wall(skin_id: str, req: Wall):
    with storage.editing_skin(skin_id) as skin:
        if set(req.members) != {p.pose_id for p in skin.poses} or set(req.groups) != set(req.members.values()):
            raise HTTPException(409, "动作列表已变化，请刷新后重新分组")
        wall = getattr(skin, "alignment", {})
        groups = wall.get("groups", {})
        for key, guide in req.groups.items():
            if req.members.get(guide.reference) != key or not guide.top < guide.chin <= guide.foot:
                raise HTTPException(422, "参考动作必须在本组，参考线按头顶、下巴、脚底排列")
            groups[key] = {**groups.get(key, {}), **guide.model_dump()}
        skin.alignment = {**wall, "members": req.members, "groups": groups}
    return skin.alignment


def digest(path):
    # Release the installed file before hashing, just like the media snapshots.
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_changed(build, path):
    source = build.get("source") or {}
    _, ns, size = fingerprint(path)
    if (source.get("filename"), source.get("size"), str(source.get("mtime_ns"))) != (path.name, size, str(ns)):
        return True
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest() != source.get("sha256")


def legacy_anchor(pid):
    key = pid.lower()
    if key in {"edge_peek", "peek_side", "dock_peek_left"}:
        return "left_edge"
    return "bottom_edge" if key.startswith("peek_bottom") or key == "peek" else "center"


@router.get("/inspection")
def inspect_skin(skin_id: str):
    skin = storage.get_skin(skin_id)
    if not skin:
        raise HTTPException(404, "角色不存在")
    issues = defaultdict(list)
    copies = defaultdict(list)
    root = storage.resolve_workspace_dir()
    for p in skin.poses:
        pid = p.pose_id

        def flag(title, detail, view="stage"):
            issues[title].append(dict(pose_id=pid, detail=detail, view=view))

        a, b = p.step1_prompt.strip(), p.step2_prompt.strip()
        for i, value in enumerate((a, b), 1):
            if not value:
                flag("提示词为空", f"Step {i}", "gacha")
        if a and a == b:
            flag("两步提示词雷同", "Step 1 = Step 2", "gacha")
        if p.layout_mode == "legacy" and (p.anchor != "center" or legacy_anchor(pid) != "center"):
            flag("旧贴边布局", "请复核锚点，可切换 anchor 后重编")
        dirs = storage.get_pose_dirs(skin_id, pid, False)
        try:
            source = None
            for key, name in (("step1_images", p.selected_image), ("step2_videos", p.selected_video)):
                if not name:
                    continue
                path = (dirs[key] / name).resolve()
                if not path.is_relative_to(root) or path.parent != dirs[key].resolve() or not path.is_file():
                    flag("选片失效", ("底图 " if key == "step1_images" else "视频 ") + name, "gacha")
                elif key == "step2_videos":
                    source = path
            folder = dirs["processed"]
            installed = False
            for kind, suffix in (("WebM", ".webm"), ("掩码", "_hitmask.png"), ("预览", "_preview.png")):
                path = folder / (pid + suffix)
                if path.resolve().is_relative_to(root) and path.is_file():
                    installed = True
                    copies[kind, digest(path)].append(pid)
            if installed:
                build = storage.list_pose_assets(skin_id, pid)["processed"].get("build")
                if not build or not build.get("params"):
                    flag("缺少构建记录", "无有效 build.json，建议舞台重编")
                elif source and source_changed(build, source):
                    flag("源视频变化", "指纹不一致，待重编")
        except (OSError, ValueError, AttributeError):
            flag("素材读取异常", "请检查文件占用与构建记录")
    for (kind, _), ids in copies.items():
        if len(ids) > 1:
            for pid in ids:
                issues["产物内容重复"].append(dict(pose_id=pid, view="stage",
                                              detail=kind + " 同 " + "、".join(i for i in ids if i != pid)))
    return issues


class Rebuild(BaseModel):
    video_filename: str
    params: ChromaParams
    layout_mode: Literal["legacy", "anchor"]
    zone_draft: ZoneDraft | None = None


@router.post("/poses/{pose_id}/rebuild")
def rebuild(skin_id: str, pose_id: str, req: Rebuild):
    with _submit_lock:
        pose, source = _selected_source(skin_id, pose_id, req.video_filename)
        if any(j["skin_id"] == skin_id and j["pose_id"] == pose_id and j["origin"] != "preview"
               and j["status"] in ("queued", "running") for j in queue.snapshot()):
            raise HTTPException(409, "动作已在队列中")
        cfg = storage.get_config()
        local = pose.chroma_override or cfg.default_chroma
        params = local.model_copy(update=req.params.model_dump(exclude_unset=True, include=set(ChromaParams.model_fields)))
        anchor = pose.anchor if req.layout_mode == "anchor" else legacy_anchor(pose_id)
        if anchor in ("left_edge", "right_edge"):
            params.offset_x_px = local.offset_x_px
            if req.layout_mode == "legacy":
                params.bottom_offset_px = local.bottom_offset_px
        elif anchor == "bottom_edge":
            params.bottom_offset_px = local.bottom_offset_px
        build = storage.list_pose_assets(skin_id, pose_id)["processed"].get("build")
        if build and build.get("params"):
            changed = (any(build["params"].get(k) != getattr(params, k) for k in ChromaParams.model_fields)
                       or build.get("layout_mode") != req.layout_mode or build.get("anchor") != pose.anchor
                       or (build.get("pipeline_version", 0) < 3 and req.layout_mode == "anchor"
                           and pose.anchor in ("left_edge", "right_edge"))
                       or (not params.fill_ratio and build.get("fill_ratio") and
                           build["fill_ratio"] != POSE_BOX_RATIO.get(pose_id.lower(), build["fill_ratio"]))
                       or source_changed(build, source))
        else:
            changed = params != local or pose.layout_mode != req.layout_mode
        if not changed:
            return {"id": None}
        folder = storage.get_pose_dirs(skin_id, pose_id, False)["processed"]
        stamp = fingerprint(source)
        with storage.editing_skin(skin_id) as skin:
            current = next((p for p in skin.poses if p.pose_id == pose_id), None)
            if current != pose:
                raise HTTPException(409, "动作已更新，请重新核对")
            current.chroma_override = params
            current.layout_mode = req.layout_mode
            if req.zone_draft:
                current.zones_pending = True
                current.zone_draft = {**(getattr(current, "zone_draft", None) or {}), **req.zone_draft.model_dump()}

        def encode(progress):
            latest, path = _selected_source(skin_id, pose_id, source.name)
            if (path != source or fingerprint(path) != stamp or latest.chroma_override != params
                    or latest.anchor != pose.anchor or latest.layout_mode != req.layout_mode):
                raise RuntimeError("选片或参数已变化，请重新提交")
            return transcode_pose_video(cfg.ffmpeg_path, source, folder, pose_id, params,
                                        anchor=pose.anchor, layout_mode=req.layout_mode, progress=progress)

        def notify(future):
            if not future.cancelled():
                event_bus.publish("media_updated", {"skin_id": skin_id, "pose_id": pose_id})

        ident, _ = queue.submit_current(storage, skin_id, pose_id, source.name, "alignment", encode, notify)
        return {"id": ident, "params": params}
