from __future__ import annotations

import json
import os
import re
import threading
from contextlib import contextmanager
from uuid import uuid4
from pathlib import Path
from typing import Dict, List, Optional

from . import manifest
from .paths import redirected
from .safe_files import commit_json, copy_file, write_json as _atomic_write_json
from .models import PoseTask, SkinTaskFile, WorkbenchConfig

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
CONFIG_FILE = DATA_DIR / "workbench_config.json"

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv"}

PUBLISH_LOCK = threading.Lock()
ARCHIVE_LOCK = threading.Lock()
_STORAGE_LOCK = manifest.LOCK


def _detect_default_downloads_dir() -> str:
    """探测当前 Windows 用户的 Downloads 目录"""
    candidates = [
        Path.home() / "Downloads",
        Path(os.environ.get("USERPROFILE", "")) / "Downloads",
    ]
    for cand in candidates:
        if cand and cand.exists():
            return str(cand)
    return str(Path.home() / "Downloads")


def _build_default_deepseek_skin() -> SkinTaskFile:
    """首次启动预置 DeepSeek 鲸鱼娘 7 个核心动作槽位"""
    base_style = (
        "2D anime cel-shaded chibi desktop pet character, DeepSeek whale maid girl with soft "
        "sky-blue hair, small fin ears, ahoge antenna hair, dark navy & white maid outfit, "
        "big fluffy pastel blue whale tail, clean crisp lineart, centered full body, "
        "solid flat pure chroma green background #00FF00, no ground shadow, no green spill, 16:9."
    )
    motion_tail = (
        "Keep solid flat #00FF00 pure chroma green background completely static with zero camera movement, "
        "smooth seamless subtle loopable animation, consistent character proportions and lineart."
    )

    poses = [
        PoseTask(
            pose_id="idle_calm",
            title="默认站姿呼吸待机",
            category="L1 公共基础",
            description="眨眼、呆毛微弹、鳍耳轻扇、大鲸鱼尾慢摆",
            step1_prompt=(
                f"{base_style} Standing upright relaxed idle pose facing slightly three-quarter front, "
                "gentle smile, hands folded neatly in front of maid apron, big whale tail curving softly behind."
            ),
            step2_prompt=(
                f"Subtle calm breathing idle loop: gentle eye blinking, ahoge bouncing lightly, "
                f"fin ears fluttering softly, big whale tail swaying slowly from side to side. {motion_tail}"
            ),
            tags=["idle", "base", "L1"],
        ),
        PoseTask(
            pose_id="drag_lifted",
            title="被鼠标揪起悬空",
            category="L1 公共基础",
            description="双脚离地微晃、手按女仆围裙、鲸鱼尾紧张微蜷",
            step1_prompt=(
                f"{base_style} Lifted up in mid-air by the collar/back of outfit, dangling feet off the ground, "
                "surprised cute expression, hands holding down maid apron skirt, whale tail curled nervously."
            ),
            step2_prompt=(
                f"Gentle dangling sway in mid-air: feet kicking lightly, maid apron fluttering slightly, "
                f"nervous blinking, whale tail twitching while curled. {motion_tail}"
            ),
            tags=["drag", "lifted", "L1"],
        ),
        PoseTask(
            pose_id="work_focus",
            title="浅橡木矮桌专注办公",
            category="L1 公共基础",
            description="跪坐矮桌前敲银灰轻薄本/写字，尾巴尖打拍子",
            step1_prompt=(
                f"{base_style} Kneeling behind a compact light-oak low desk, focused expression typing on a "
                "sleek silver ultrabook laptop, big whale tail resting to the side."
            ),
            step2_prompt=(
                f"Focused working loop: fingers typing rhythmically on laptop keyboard, occasional eye blink "
                f"and slight head nod, whale tail tip tapping a gentle beat. {motion_tail}"
            ),
            tags=["work", "focus", "L1"],
        ),
        PoseTask(
            pose_id="sleep_cushion",
            title="软垫抱尾侧蜷熟睡",
            category="L1 公共基础",
            description="燕麦色椭圆软垫抱大鲸鱼尾侧蜷熟睡",
            step1_prompt=(
                f"{base_style} Curled up peacefully asleep on an oatmeal-colored oval soft cushion, "
                "hugging her big fluffy whale tail, closed eyes with serene sleeping expression."
            ),
            step2_prompt=(
                f"Peaceful sleeping breathing loop: gentle rhythmic rise and fall of shoulders and chest, "
                f"tiny twitch of fin ear, slow soft tail hug movement. {motion_tail}"
            ),
            tags=["sleep", "rest", "L1"],
        ),
        PoseTask(
            pose_id="think_r1",
            title="R1 深度思考模式",
            category="L2 角色招牌",
            description="矮桌托腮思索、头顶天线呆毛轻抖",
            step1_prompt=(
                f"{base_style} Sitting at a light-oak low desk resting chin on one hand in deep thoughtful pose, "
                "curious analytical eyes looking slightly upward, ahoge antenna perked up."
            ),
            step2_prompt=(
                f"Deep thinking loop: ahoge antenna trembling and bobbing softly as if receiving signals, "
                f"subtle eye glance and slow blinking, gentle sway of whale tail. {motion_tail}"
            ),
            tags=["think", "r1", "signature", "L2"],
        ),
        PoseTask(
            pose_id="happy_tail_hug",
            title="捧马克杯开心摇尾",
            category="L2 角色招牌",
            description="开心捧白瓷马克杯微笑摇大鲸鱼尾",
            step1_prompt=(
                f"{base_style} Standing happily holding a warm white ceramic mug with both hands near chest, "
                "bright cheerful closed-eye smile, fluffy whale tail raised playfully."
            ),
            step2_prompt=(
                f"Happy cozy loop: joyful gentle body bounce while holding the white ceramic mug, "
                f"whale tail wagging cheerfully back and forth, fin ears perking happily. {motion_tail}"
            ),
            tags=["happy", "mug", "signature", "L2"],
        ),
        PoseTask(
            pose_id="busy_overload",
            title="服务器繁忙晕乎乎",
            category="L3 隐藏彩蛋",
            description="“服务器繁忙”蚊香圈圈眼捂头晕乎乎",
            step1_prompt=(
                f"{base_style} Cute dizzy overloaded pose with anime spiral swirl eyes, both hands holding head "
                "in flustered panic, ahoge spinning crookedly, whale tail puffed up."
            ),
            step2_prompt=(
                f"Comedic dizzy overload loop: body swaying unsteadily left and right, hands rubbing head, "
                f"spiral eyes dizzy motion, ahoge wobbling rapidly. {motion_tail}"
            ),
            tags=["busy", "overload", "easter_egg", "L3"],
        ),
    ]

    return SkinTaskFile(
        skin_id="deepseek_whale",
        name="DeepSeek 鲸鱼娘",
        description="预置首批 7 个核心动作槽位（L1 公共基础 / L2 角色招牌 / L3 隐藏彩蛋）",
        poses=poses,
    )


def sanitize_id(raw: str) -> str:
    """规范化 skin_id / pose_id 为小写英文数字下划线"""
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", raw.strip()).strip("_").lower()
    if not cleaned:
        raise ValueError("ID 不能为空，仅允许英文字母、数字和下划线")
    return cleaned


class MissingSkin(LookupError):
    pass


class StorageManager:
    """负责配置与各皮肤任务队列的线程安全持久化管理"""

    def initialize(self) -> None:
        """仅在首次启动时创建本地文件，导入模块和查询不会初始化。"""
        with _STORAGE_LOCK:
            if not CONFIG_FILE.exists():
                cfg = WorkbenchConfig(watch_dir=_detect_default_downloads_dir())
                _atomic_write_json(CONFIG_FILE, cfg.model_dump())

            existing_skins = list(DATA_DIR.glob("tasks_*.json"))
            if not existing_skins and not any(DATA_DIR.glob(".removed-*.json")):
                default_skin = _build_default_deepseek_skin()
                self.save_skin(default_skin)

    def _stored_config(self) -> WorkbenchConfig:
        if not CONFIG_FILE.exists():
            return WorkbenchConfig(watch_dir=_detect_default_downloads_dir())
        return WorkbenchConfig.model_validate_json(CONFIG_FILE.read_text(encoding="utf-8-sig"))

    def get_config(self) -> WorkbenchConfig:
        with _STORAGE_LOCK:
            cfg = self._stored_config()
            cfg.watch_dir = os.path.expandvars(cfg.watch_dir)
            base = Path(cfg.mochidesk_dir)
            if base.name.lower() == "skins":
                base = base.parent
                cfg.mochidesk_dir = str(base)
            if base.name.casefold() == "starcatpet":
                cfg.mochidesk_dir = WorkbenchConfig.model_fields["mochidesk_dir"].default
            if os.getenv("MOCHIDESK_DIR"):
                override = Path(os.environ["MOCHIDESK_DIR"])
                cfg.mochidesk_dir = str(override.parent if override.name.lower() == "skins" else override)
            return cfg

    def patch_config(self, fields: dict) -> WorkbenchConfig:
        """在原始配置上合并，避免将环境变量解析结果或旧标签页的其他值写回。"""
        with _STORAGE_LOCK:
            data = self._stored_config().model_dump()
            effective = self.get_config().model_dump()
            for key, value in fields.items():
                if value == effective.get(key):
                    continue
                if key in ("active_slot", "default_chroma"):
                    data[key].update(value)
                else:
                    data[key] = value
            self.save_config(WorkbenchConfig.model_validate(data))
            return self.get_config()

    def save_config(self, config: WorkbenchConfig) -> WorkbenchConfig:
        with _STORAGE_LOCK:
            _atomic_write_json(CONFIG_FILE, config.model_dump())
            return config

    def resolve_workspace_dir(self, config: Optional[WorkbenchConfig] = None) -> Path:
        cfg = config or self.get_config()
        ws = Path(cfg.workspace_dir)
        if not ws.is_absolute():
            ws = BASE_DIR / ws
        return ws.resolve()

    def _skin_file_path(self, skin_id: str) -> Path:
        return DATA_DIR / f"tasks_{skin_id}.json"

    def removed_marker(self, sid):
        return DATA_DIR / f".removed-{sid}.json"

    def list_skins(self) -> List[SkinTaskFile]:
        with _STORAGE_LOCK:
            skins: List[SkinTaskFile] = []
            ids = {p.stem[6:] for p in DATA_DIR.glob("tasks_*.json")}
            root = Path(self.get_config().mochidesk_dir) / "skins"
            ids.update(p.parent.name for p in root.glob("*/skin.json"))
            for sid in sorted(ids):
                try:
                    skin = self.get_skin(sid)
                    if skin:
                        skins.append(skin)
                except (OSError, ValueError, KeyError):
                    continue
            return skins

    def get_skin(self, skin_id: str) -> Optional[SkinTaskFile]:
        with _STORAGE_LOCK:
            target = manifest.path_for(self.get_config().mochidesk_dir, skin_id)
            path = self._skin_file_path(skin_id)
            if not path.exists() and self.removed_marker(skin_id).exists():
                return None
            doc = manifest.load(target)
            if not path.exists():
                if doc is None:
                    return None
                raw = {"skin_id": skin_id, "name": doc.get("name") or skin_id}
            else:
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
            skin = SkinTaskFile.model_validate(raw)
            if skin.skin_id != skin_id:
                raise ValueError("任务文件与皮肤 ID 不一致")
            manifest.merge(skin, doc)
            return skin

    @contextmanager
    def editing_skin(self, sid):
        """仅在同步代码段内使用，禁止持锁跨 await。"""
        with _STORAGE_LOCK:
            skin = self.get_skin(sid)
            if skin is None:
                raise MissingSkin("皮肤不存在")
            yield skin
            self.save_skin(skin)

    def migrate(self, sid: str) -> list[Path]:
        """显式补齐历史字段。在本地保留原文件，任何安装失败均尝试回滚。"""
        with _STORAGE_LOCK:
            skin = self.get_skin(sid)
            if skin is None:
                raise ValueError("皮肤不存在")
            target = manifest.path_for(self.get_config().mochidesk_dir, sid)
            task = self._skin_file_path(sid)
            changes = {}
            if CONFIG_FILE.exists():
                raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
                config = self._stored_config().model_dump()
                if raw != config:
                    changes[CONFIG_FILE] = config
            if task.exists():
                raw = json.loads(task.read_text(encoding="utf-8-sig"))
                local = SkinTaskFile.model_validate(raw).model_dump()
                if raw != local:
                    changes[task] = local
            doc = manifest.load(target)
            if manifest.merge(skin, doc, migrate=True):
                from .soul import guard
                guard(target, doc)
                changes[target] = doc
            if changes:
                backup = DATA_DIR / "backups" / f"{sid}-{uuid4().hex}"
                for path in changes:
                    copy_file(path, backup / path.name)
                commit_json(changes)
            return list(changes)

    def save_skin(self, skin: SkinTaskFile) -> SkinTaskFile:
        with _STORAGE_LOCK:
            _atomic_write_json(self._skin_file_path(skin.skin_id), skin.model_dump())
            return skin

    def create_skin(self, skin_id: str, name: str, description: str = "", package="blank") -> SkinTaskFile:
        with _STORAGE_LOCK:
            sid = sanitize_id(skin_id)
            if self.removed_marker(sid).exists() and manifest.path_for(self.get_config().mochidesk_dir, sid).exists():
                raise ValueError("此 ID 仍有已发布的皮肤，请使用其他 ID")
            if self.get_skin(sid) is not None:
                raise ValueError(f"皮肤 '{sid}' 已存在")
            skin = SkinTaskFile(skin_id=sid, name=name.strip() or sid, description=description.strip(), poses=[])
            from .prompts import supplement
            supplement(skin, package)
            return self.save_skin(skin)

    def get_pose_dirs(self, skin_id: str, pose_id: str, create: bool = True) -> Dict[str, Path]:
        ws = self.resolve_workspace_dir()
        if not all(re.fullmatch(r"[a-zA-Z0-9_-]+", part) for part in (skin_id, pose_id)):
            raise ValueError("无效目录名")
        pose_root = ws / skin_id / pose_id
        dirs = {
            "root": pose_root,
            "step1_images": pose_root / "step1_images",
            "step2_videos": pose_root / "step2_videos",
            "processed": pose_root / "processed",
        }
        if any(redirected(d) for d in (ws / skin_id, *dirs.values())):
            raise ValueError("工作区目录重定向")
        if create:
            for d in dirs.values():
                d.mkdir(parents=True, exist_ok=True)
        return dirs

    def list_pose_assets(self, skin_id: str, pose_id: str) -> dict:
        """列出某个动作已归档的底图、原始视频及转码产物"""
        dirs = self.get_pose_dirs(skin_id, pose_id, create=False)
        ws = self.resolve_workspace_dir()

        def _rel_url(p: Path) -> str:
            rel = p.relative_to(ws).as_posix()
            mtime = p.stat().st_mtime_ns
            return f"/workspace/{rel}?t={mtime}"

        images = []
        if dirs["step1_images"].exists():
            for p in sorted(dirs["step1_images"].iterdir()):
                if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
                    images.append({
                        "filename": p.name,
                        "abs_path": str(p),
                        "url": _rel_url(p),
                        "size_bytes": p.stat().st_size,
                        "mtime": p.stat().st_mtime,
                    })

        videos = []
        if dirs["step2_videos"].exists():
            for p in sorted(dirs["step2_videos"].iterdir()):
                if p.is_file() and p.suffix.lower() in VIDEO_EXTS:
                    videos.append({
                        "filename": p.name,
                        "abs_path": str(p),
                        "url": _rel_url(p),
                        "size_bytes": p.stat().st_size,
                        "mtime": p.stat().st_mtime,
                    })

        processed = {}
        proc_dir = dirs["processed"]
        if proc_dir.exists():
            webm = proc_dir / f"{pose_id}.webm"
            hitmask = proc_dir / f"{pose_id}_hitmask.png"
            preview = proc_dir / f"{pose_id}_preview.png"
            build = proc_dir / "build.json"
            if build.is_file():
                try:
                    doc = json.loads(build.read_text("utf8"))
                    if isinstance(doc, dict):
                        processed["build"] = doc
                except (OSError, ValueError):
                    pass
            if webm.exists():
                processed["webm"] = {
                    "filename": webm.name,
                    "abs_path": str(webm),
                    "url": _rel_url(webm),
                    "size_bytes": webm.stat().st_size,
                    "mtime": webm.stat().st_mtime,
                }
            if hitmask.exists():
                processed["hitmask"] = {
                    "filename": hitmask.name,
                    "abs_path": str(hitmask),
                    "url": _rel_url(hitmask),
                    "size_bytes": hitmask.stat().st_size,
                    "mtime": hitmask.stat().st_mtime,
                }
            if preview.exists():
                processed["preview"] = {
                    "filename": preview.name,
                    "abs_path": str(preview),
                    "url": _rel_url(preview),
                    "size_bytes": preview.stat().st_size,
                    "mtime": preview.stat().st_mtime,
                }

        if not processed:
            pair = manifest.published_pair(self.get_config().mochidesk_dir, skin_id, pose_id)
            for key, path in pair.items():
                stat = path.stat()
                processed[key] = {
                    "url": f"/api/skins/{skin_id}/poses/{pose_id}/published/{key}?t={stat.st_mtime_ns}",
                    "filename": path.name, "size_bytes": stat.st_size, "mtime": stat.st_mtime,
                }
            if pair:
                processed["published_only"] = True

        return {
            "images": images,
            "videos": videos,
            "processed": processed,
        }

    def next_asset_path(self, skin_id: str, pose_id: str, kind: str, ext: str) -> Path:
        """生成递增序号的归档路径，如 think_r1_img_01.jpg 或 think_r1_raw_01.mp4"""
        dirs = self.get_pose_dirs(skin_id, pose_id, create=True)
        ext = ext.lower() if ext.startswith(".") else f".{ext.lower()}"
        if kind == "image":
            folder = dirs["step1_images"]
            prefix = f"{pose_id}_img_"
        else:
            folder = dirs["step2_videos"]
            prefix = f"{pose_id}_raw_"

        max_idx = 0
        pattern = re.compile(rf"^{re.escape(prefix)}(\d+)\.", re.IGNORECASE)
        for p in folder.iterdir():
            m = pattern.match(p.name)
            if m:
                max_idx = max(max_idx, int(m.group(1)))

        return folder / f"{prefix}{max_idx + 1:02d}{ext}"
