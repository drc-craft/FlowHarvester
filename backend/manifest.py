"""MochiDesk v2. Patch the original dict so unknown extensions survive."""
import json
from copy import deepcopy
import re
import threading
from pathlib import Path

from .models import PoseTask, ZoneDraft
from .paths import redirected, contained
from .safe_files import commit_json

LOCK = threading.RLock()
LEVEL = {"core": "L1 公共基础", "signature": "L2 角色招牌", "easter_egg": "L3 隐藏彩蛋"}
CATEGORY = {v[:2]: k for k, v in LEVEL.items()}
KNOWN = {
    "tantrum_sit_thump": ("💢 坐地生闷气", "core"),
    "bow_503_kneel": ("🙇‍♀️ 503 繁忙致歉", "easter_egg"),
    "float_tube_chill": ("🛟 泳圈摸鱼汽水", "signature"),
    "squat_whale_spout": ("🐳 团子蹲喷水花", "signature"),
}


def path_for(root, sid):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", sid):
        raise ValueError("无效皮肤 ID")
    path = Path(root) / "skins" / sid / "skin.json"
    if any(redirected(p) for p in (path.parent.parent, path.parent, path)):
        raise ValueError("皮肤目录或清单重定向")
    return path


def load(path):
    if not path.exists():
        return None
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(doc, dict) or doc.get("id") != path.parent.name:
        raise ValueError(f"皮肤 ID 或清单异常：{path}")
    for field in ("poses", "persona", "theme", "fallbacks"):
        if not isinstance(doc.get(field, {}), dict):
            raise ValueError(f"{field} 必须为对象")
    for key, entry in doc.get("poses", {}).items():
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", key) or not isinstance(entry, dict):
            raise ValueError(f"动作条目异常：{key}")
    return doc


def tags_for(category, tags):
    required = [LEVEL[category][:2]]
    if category != "core":
        required.append(category)
    return list(dict.fromkeys(t.strip() for t in [*tags, *required] if t.strip()))


ZONE_KEYS = ("head", "belly", "tail", "special")


def read_zones(owner):
    zones = owner.get("zones") if isinstance(owner, dict) else None
    result = {}
    if isinstance(zones, dict):
        for key in ZONE_KEYS:
            if key in zones:
                try:
                    result.update(ZoneDraft(source="", zones={key: zones[key]}).zones)
                except ValueError:
                    continue
    return result


def patch_zones(owner, zones):
    previous = owner.get("zones")
    extra = {k: v for k, v in previous.items() if k not in ZONE_KEYS} if isinstance(previous, dict) else {}
    updated = {**extra, **ZoneDraft(source="", zones=zones).zones}
    if updated:
        owner["zones"] = updated
    else:
        owner.pop("zones", None)


def video_entry(entry):
    return entry.get("kind", "video") == "video"


def published_pair(root, sid, pid):
    path = path_for(root, sid)
    entry = (load(path) or {}).get("poses", {}).get(pid)
    if not entry or not video_entry(entry):
        return {}
    pair = {}
    for key, field, suffix in (("webm", "video", ".webm"), ("hitmask", "hitmask", ".png")):
        name = entry.get(field)
        if not isinstance(name, str) or Path(name).is_absolute() or ":" in name:
            return {}
        asset = path.parent / name
        if (asset.suffix.lower() != suffix or not contained(path.parent, asset)
                or not asset.is_file() or not asset.stat().st_size):
            return {}
        pair[key] = asset
    return pair


def patch_globals(doc, fields):
    for key, value in fields.items():
        if key == "defaultPose" and value not in doc.get("poses", {}):
            raise ValueError("默认动作必须先发布")
        if key == "zones":
            if doc.get("interaction") is None:
                doc["interaction"] = {}
            if not isinstance(doc["interaction"], dict):
                raise ValueError("interaction 必须为对象")
            patch_zones(doc["interaction"], value)
        elif key in ("name", "defaultPose"):
            doc[key] = value
        else:
            section = "persona" if key == "systemPrompt" else "theme"
            doc.setdefault(section, {})[key] = value


def initial(skin, size=600):
    doc = {"id": skin.skin_id, "name": skin.name, "version": "1.0.0", "author": "MochiDesk",
           "canvasSize": [size, size], "poses": {}, "fallbacks": {}, "theme": {},
           "persona": {"systemPrompt": skin.description or f"你是桌面伙伴「{skin.name}」。",
                       "ttsVoiceUri": "", "ttsSpeed": 1.0}}
    patch_globals(doc, skin.draft_globals)
    return doc


def merge(skin, doc, migrate=False):
    """Existing disk values win. Fill only missing fields for historical poses."""
    if doc is None:
        return False
    skin.name = doc.get("name") or skin.name
    local = {p.pose_id: p for p in skin.poses}
    changed = False
    for key, entry in doc.get("poses", {}).items():
        pose = local.get(key)
        known = KNOWN.get(key) if skin.skin_id == "deepseek_whale" else None
        if not pose:
            pose = PoseTask(pose_id=key, title=key, category=LEVEL[known[1] if known else "core"])
            skin.poses.append(pose)
        label = (entry.get("label") or "").strip()
        title = pose.title.strip()
        if known and (not re.search("[一-鿿]", title) or title == known[0].split(" ", 1)[1]):
            title = known[0]
        pose.title = label or title or key
        category = entry.get("category") or CATEGORY[pose.category[:2]]
        pose.category = LEVEL.get(category, pose.category)
        pose.anchor = entry.get("anchor") or "center"
        pose.menuVisible = entry.get("menuVisible", True)
        pose.loop = entry.get("loop", True)
        pose.slots = [k for k, v in doc.get("fallbacks", {}).items() if v == key]
        pose.tags = entry.get("tags") or pose.tags
        if not video_entry(entry):
            continue
        if not getattr(pose, "zones_pending", hasattr(pose, "zone_draft")):
            pose.zones_pending = False
            if "zones" in entry or hasattr(pose, "zone_draft"):
                previous = getattr(pose, "zone_draft", None) or {}
                pose.zone_draft = {**previous, "source": previous.get("source", pose.selected_video or ""),
                                   "zones": read_zones(entry)}
        if migrate and category in LEVEL and (key in local or known) and (not label or not entry.get("category") or not entry.get("tags")):
            before = entry.copy()
            if not label and pose.title != key:
                entry["label"] = pose.title
            entry["category"] = category
            pose.tags = entry["tags"] = tags_for(category, pose.tags)
            changed |= before != entry
    return changed


def update_menu(doc, pose, fields, slots=None):
    entry = doc["poses"][pose.pose_id]
    if not video_entry(entry) and fields.keys() & {"title", "category", "tags", "anchor", "menuVisible", "loop"}:
        raise ValueError("非视频姿态只读")
    category = CATEGORY[pose.category[:2]]
    values = {"title": pose.title, "category": category, "anchor": pose.anchor,
              "menuVisible": pose.menuVisible, "loop": pose.loop}
    for key in fields.keys() & values.keys():
        entry["label" if key == "title" else key] = values[key]
    if "category" in fields or "tags" in fields or (not entry.get("tags") and "title" in fields):
        pose.tags = entry["tags"] = tags_for(category, pose.tags)
    for slot, enabled in (slots or {}).items():
        fallbacks = doc.setdefault("fallbacks", {})
        if enabled:
            fallbacks[slot] = pose.pose_id
        elif fallbacks.get(slot) == pose.pose_id:
            del fallbacks[slot]


def edit(store, sid, fields, pid=None):
    with LOCK:
        fields = fields.copy()
        skin = store.get_skin(sid)
        if not skin:
            raise ValueError("皮肤不存在")
        path = path_for(store.get_config().mochidesk_dir, sid)
        original = load(path)
        doc = deepcopy(original)
        merge(skin, doc)
        if pid is None:
            patch_globals(doc if doc is not None else initial(skin), fields)
            if doc is None:
                skin.draft_globals.update(fields)
            skin.name = fields.get("name", skin.name)
        else:
            pose = next((p for p in skin.poses if p.pose_id == pid), None)
            if not pose:
                raise ValueError("动作不存在")
            for kind in ("image", "video"):
                key, flag = "selected_" + kind, kind + "_confirmed"
                if key in fields and fields[key] != getattr(pose, key):
                    if fields.get(flag):
                        raise ValueError("选片已变化，请刷新后确认")
                    fields[flag] = False
            slots = fields.pop("slots", {})
            if fields.pop("clear_chroma_override", False):
                fields["chroma_override"] = None
            if "anchor" in fields:
                fields.setdefault("layout_mode", "anchor")
            if "title" in fields:
                fields["title"] = fields["title"].strip()
                if not fields["title"]:
                    raise ValueError("标题不能为空")
            if fields.get("category", pose.category) != pose.category:
                reserved = {"L1", "L2", "L3", "signature", "easter_egg"}
                fields["tags"] = [t for t in fields.get("tags", pose.tags) if t not in reserved]
            override = fields.get("chroma_override")
            if override is not None and pose.chroma_override is not None:
                fields["chroma_override"] = pose.chroma_override.model_copy(
                    update=override.model_dump(exclude_unset=True))
            if "zone_draft" in fields:
                pose.zones_pending = True
                fields["zone_draft"] = {**(getattr(pose, "zone_draft", None) or {}), **fields["zone_draft"]}
            for k, v in fields.items():
                setattr(pose, k, v)
            published = doc is not None and pid in doc.get("poses", {})
            if published:
                if slots or fields.keys() & {"title", "category", "tags", "anchor", "menuVisible", "loop"}:
                    update_menu(doc, pose, fields, slots)
                    merge(skin, doc)
            else:
                pose.tags = tags_for(CATEGORY[pose.category[:2]], pose.tags)
                bound = dict.fromkeys(pose.slots, True)
                bound.update(slots)
                pose.slots = [k for k, v in bound.items() if v]
        if doc is not None and (pid is None or published) and doc != original:
            if load(path) != original:
                raise ValueError("清单已在外部修改，请刷新后重试")
            from .soul import guard
            guard(path, doc)
            commit_json({store._skin_file_path(sid): skin.model_dump(), path: doc})
        else:
            store.save_skin(skin)
        return skin if pid is None else pose
