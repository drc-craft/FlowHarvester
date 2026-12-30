from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from . import manifest, soul
from .chroma import POSE_BOX_RATIO
from .paths import redirected
from .storage import PUBLISH_LOCK
from .models import ChromaParams, PoseTask, PublishRequest, SkinTaskFile
from .safe_files import TargetBusy, commit_files, job_lock, write_json


def publish_pose_to_mochidesk(
    mochidesk_dir: str,
    skin: SkinTaskFile,
    pose: PoseTask,
    webm_src: Path,
    hitmask_src: Path,
    canvas_size: int = 600,
    loop_override: Optional[bool] = None,
    tags_override: Optional[List[str]] = None,
) -> Dict[str, object]:
    path = manifest.path_for(mochidesk_dir, skin.skin_id)
    pid = pose.pose_id
    target_webm = path.parent / "anims" / f"{pid}.webm"
    target_mask = path.parent / "hitmasks" / f"{pid}_hitmask.png"
    if any(redirected(p) for p in (target_webm.parent, target_mask.parent, target_webm, target_mask,
                                    webm_src, hitmask_src)):
        raise ValueError("媒体路径重定向")
    with job_lock(webm_src.parent):
        with manifest.LOCK:
            before = manifest.load(path)
            soul.guard(path, before or {})
            if before is None and hasattr(skin, "soul_draft"):
                soul.validate(skin.soul_draft, [pid])
            existing = (before or {}).get("poses", {}).get(pid, {})
        if not manifest.video_entry(existing):
            raise ValueError("非视频姿态只读")
        # Publish the displayed pair only. Pending batches belong to /retry.
        with commit_files([(webm_src, target_webm), (hitmask_src, target_mask)]), manifest.LOCK:
            # Read after potentially slow asset retries. Preserve concurrent metadata edits.
            doc = manifest.load(path)
            first = doc is None
            if first:
                doc = manifest.initial(skin, canvas_size)
                doc["defaultPose"] = pid
                doc["fallbacks"]["default"] = pid
            new_pose = pid not in doc.get("poses", {})
            entry = doc.setdefault("poses", {}).setdefault(pid, {})
            if not manifest.video_entry(entry):
                raise ValueError("非视频姿态只读")
            if getattr(pose, "zones_pending", hasattr(pose, "zone_draft")):
                manifest.patch_zones(entry, pose.zone_draft["zones"])
            category = entry.get("category") or manifest.CATEGORY[pose.category[:2]]
            tags = entry.get("tags") or pose.tags
            entry.update({
                "kind": "video", "video": f"anims/{pid}.webm", "hitmask": f"hitmasks/{pid}_hitmask.png",
                "loop": entry.get("loop", pose.loop) if loop_override is None else loop_override,
                "label": entry.get("label") or pose.title.strip() or pid,
                "category": category,
                "anchor": entry.get("anchor") or pose.anchor,
                "menuVisible": entry.get("menuVisible", pose.menuVisible),
                "tags": manifest.tags_for(category, [*tags, *(tags_override or [])]),
            })
            if new_pose and pose.slots:
                doc.setdefault("fallbacks", {}).update(dict.fromkeys(pose.slots, pid))
            soul.guard(path, doc)
            if first and hasattr(skin, "soul_draft"):
                if any(path.with_name(n).exists() for n in ("life.json", "dialogues.json")):
                    raise ValueError("发现已有灵魂或台词，禁止覆盖")
                soul.commit(path, doc, skin.soul_draft)
            else:
                write_json(path, doc)

    return {"published_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "skin_dir": str(path.parent), "webm_path": str(target_webm),
            "hitmask_path": str(target_mask), "manifest_path": str(path), "pose_entry": entry}


def publish_existing(store, skin_id: str, pose_id: str, req: PublishRequest):
    """Only copy the installed media pair. No encoder, watcher or pending job dependency."""
    with PUBLISH_LOCK:
        return _publish(store, skin_id, pose_id, req)


def _publish(store, skin_id, pose_id, req):
    cfg = store.get_config()
    skin = store.get_skin(skin_id)
    if not skin:
        raise LookupError("皮肤不存在")
    pose = next((p for p in skin.poses if p.pose_id == pose_id), None)
    if not pose:
        raise LookupError("动作不存在")
    folder = store.get_pose_dirs(skin_id, pose_id, create=False)["processed"]
    webm = folder / f"{pose_id}.webm"
    mask = folder / f"{pose_id}_hitmask.png"
    path = manifest.path_for(cfg.mochidesk_dir, skin_id)
    if not webm.exists() and not mask.exists() and manifest.published_pair(cfg.mochidesk_dir, skin_id, pose_id):
        # Imported skin: only patch the requested metadata, never copy from the target.
        with manifest.LOCK:
            doc = manifest.load(path)
            soul.guard(path, doc)
            entry = doc["poses"][pose_id]
            if not manifest.video_entry(entry):
                raise ValueError("非视频姿态只读")
            if getattr(pose, "zones_pending", False):
                manifest.patch_zones(entry, pose.zone_draft["zones"])
                write_json(path, doc)
            result = {"manifest_path": str(path), "skin_dir": str(path.parent), "pose_entry": entry,
                      "published_at": datetime.now().astimezone().isoformat(timespec="seconds")}
    else:
        result = publish_pose_to_mochidesk(
            cfg.mochidesk_dir, skin, pose, webm, mask,
            (pose.chroma_override or cfg.default_chroma).canvas_size, req.loop, req.tags,
        )
    submitted = getattr(pose, "zone_draft", None)
    with manifest.LOCK:
        latest = store.get_skin(skin_id)
        pose = next((p for p in latest.poses if p.pose_id == pose_id), pose)
        if getattr(pose, "zone_draft", None) == submitted:
            pose.zones_pending = False
        pose.published_at = result["published_at"]
        if hasattr(latest, "soul_draft") and getattr(skin, "soul_draft", None) == latest.soul_draft:
            del latest.soul_draft
        store.save_skin(latest)
        path = Path(result["manifest_path"])
        revision = str(path.stat().st_mtime_ns)
        doc = manifest.load(path)
    return {"published": result, "pose": pose.model_dump(), "manifest": doc, "revision": revision}


def _valid_pair(folder, pid):
    """Probe only installed files. Do not enumerate staging directories or invoke FFmpeg."""
    import cv2
    from PIL import Image
    webm, mask = folder / f"{pid}.webm", folder / f"{pid}_hitmask.png"
    if redirected(webm) or redirected(mask):
        return False
    try:
        with webm.open("rb") as stream:
            header = stream.read(4096)
        if not header.startswith(b"\x1aE\xdf\xa3") or b"webm" not in header or b"V_VP9" not in header:
            return False
        with Image.open(mask, formats=["PNG"]) as image:
            image.verify()
        reader = cv2.VideoCapture(str(webm), cv2.CAP_FFMPEG)
        try:
            ok, frame = reader.read()
            return ok and frame is not None
        finally:
            reader.release()
    except (OSError, ValueError, SyntaxError, cv2.error):
        return False


def _warning(pose, processed, cfg, videos):
    build = processed.get("build") or {}
    if getattr(pose, "zones_pending", hasattr(pose, "zone_draft")):
        return "热区有变更，请核对与已安装成片的对齐"
    if not build.get("params"):
        return "无构建记录，无法核对参数"
    params = pose.chroma_override or cfg.default_chroma
    source = build.get("source") or {}
    video = next((v for v in videos if v["filename"] == pose.selected_video), None)
    if (not video or source.get("filename") != pose.selected_video
            or source.get("size") != video["size_bytes"]
            or str(source.get("mtime_ns")) != video["url"].split("?t=")[-1]
            or build.get("layout_mode") != pose.layout_mode or build.get("anchor") != pose.anchor
            or (build.get("pipeline_version", 0) < 3 and pose.layout_mode == "anchor"
                and pose.anchor in ("left_edge", "right_edge"))
            or (not params.fill_ratio and build.get("fill_ratio") and
                build["fill_ratio"] != POSE_BOX_RATIO.get(pose.pose_id.lower(), build["fill_ratio"]))
            or any(build["params"].get(k) != getattr(params, k) for k in ChromaParams.model_fields)):
        return "选片、摆位或参数待重编"


def publish_all(store, sid, confirmed=False, check_only=False):
    with PUBLISH_LOCK:
        skin = store.get_skin(sid)
        if not skin:
            raise LookupError("角色不存在")
        cfg = store.get_config()
        doc = manifest.load(manifest.path_for(cfg.mochidesk_dir, sid)) or {}
        ready, warnings, skipped, published = {}, {}, {}, []
        for pose in skin.poses:
            pid = pose.pose_id
            if not manifest.video_entry(doc.get("poses", {}).get(pid, {})):
                skipped[pid] = "非视频姿态"
                continue
            folder = store.get_pose_dirs(sid, pid, False)["processed"]
            with job_lock(folder):
                if not _valid_pair(folder, pid):
                    skipped[pid] = "无有效本地媒体对"
                    continue
                assets = store.list_pose_assets(sid, pid)
                warning = _warning(pose, assets["processed"], cfg, assets["videos"])
                if warning:
                    warnings[pid] = warning
                ready[pid] = folder
        if not check_only and (confirmed or not warnings):
            for pid, folder in ready.items():
                try:
                    with job_lock(folder):
                        if store.get_config().mochidesk_dir != cfg.mochidesk_dir or not _valid_pair(folder, pid):
                            raise ValueError("目录或产物已变化")
                        _publish(store, sid, pid, PublishRequest())
                        published.append(pid)
                except (OSError, ValueError, LookupError, TargetBusy) as exc:
                    skipped[pid] = str(exc)
        return {"warnings": warnings, "needs_confirmation": bool(warnings and not confirmed),
                "published": published, "skipped": skipped}
