from __future__ import annotations

import asyncio
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from .manifest import LOCK
from .jobs import queue, encode_guard
from .safe_files import cleanup, copy_file, fingerprint, TargetBusy
from .processor import transcode_pose_video
from .storage import ARCHIVE_LOCK, IMAGE_EXTS, VIDEO_EXTS, StorageManager

TEMP_EXTS = {".crdownload", ".tmp", ".part", ".opdownload", ".download", ".partial"}
POSE_TAG_RE = re.compile(r"POSE_([A-Za-z0-9_]+)", re.IGNORECASE)


class EventBus:
    """线程安全的 SSE 事件广播器"""

    def __init__(self) -> None:
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._queues: Set[asyncio.Queue] = set()
        self._lock = threading.Lock()

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        with self._lock:
            self._queues.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._queues.discard(q)

    def publish(self, event_type: str, payload: Dict[str, Any]) -> None:
        msg = {"type": event_type, "ts": time.time(), **payload}
        with self._lock:
            queues = list(self._queues)
        loop = self._loop
        if loop and not loop.is_closed():
            for q in queues:
                def _put(target_q: asyncio.Queue = q, item: dict = msg) -> None:
                    try:
                        if target_q.full():
                            target_q.get_nowait()
                        target_q.put_nowait(item)
                    except Exception:
                        pass
                loop.call_soon_threadsafe(_put)


def _wait_file_ready(path: Path, retries: int = 90, interval: float = 0.12) -> bool:
    """等待浏览器完成文件写入并释放 Windows 文件锁"""
    last_stamp = None
    stable_hits = 0
    for _ in range(retries):
        if not path.exists() or not path.is_file():
            return False
        try:
            stamp = fingerprint(path)
            if stamp[2] > 0 and stamp == last_stamp:
                # 尝试以追加读写模式打开验证未被浏览器独占锁定
                with open(path, "r+b"):
                    stable_hits += 1
                    if stable_hits >= 2:
                        return True
            else:
                stable_hits = 0
                last_stamp = stamp
        except OSError:
            stable_hits = 0
        time.sleep(interval)
    return False


class _DownloadEventHandler(FileSystemEventHandler):
    def __init__(self, on_candidate: Callable[[Path], None]) -> None:
        super().__init__()
        self._on_candidate = on_candidate

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._on_candidate(Path(str(event.src_path)))

    def on_moved(self, event: FileSystemEvent) -> None:
        if not event.is_directory and getattr(event, "dest_path", None):
            self._on_candidate(Path(str(event.dest_path)))


class DownloadWatcherService:
    """监听浏览器下载目录并按指纹/激活槽位自动归档与触发预览转码"""

    def __init__(self, storage: StorageManager, bus: EventBus) -> None:
        self.storage = storage
        self.bus = bus
        self._observer: Optional[Observer] = None
        self._watching_dir: Optional[str] = None
        self._last_error: str = ""
        self._lock = threading.RLock()
        self._archive_lock = ARCHIVE_LOCK
        self._inflight: Set[str] = set()
        self._pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="fh_worker")

    def status(self) -> Dict[str, Any]:
        with self._lock:
            cfg = self.storage.get_config()
            running = self._observer is not None and self._observer.is_alive()
            watch_exists = Path(cfg.watch_dir).exists()
            return {
                "enabled": cfg.watcher_enabled,
                "running": running,
                "watch_dir": cfg.watch_dir,
                "watch_dir_exists": watch_exists,
                "error": self._last_error,
            }

    def sync_with_config(self) -> Dict[str, Any]:
        """根据最新配置启动、重启或停止目录监听（捕获权限/路径异常防止阻断服务启动）"""
        with self._lock:
            cfg = self.storage.get_config()
            self._last_error = ""
            if not cfg.watcher_enabled:
                self.stop()
                return self.status()

            watch_path = Path(cfg.watch_dir)
            if not watch_path.exists():
                self.stop()
                self._last_error = f"监听目录不存在: {cfg.watch_dir}"
                return self.status()

            if self._observer and self._observer.is_alive() and self._watching_dir == str(watch_path):
                return self.status()

            self.stop()
            try:
                observer = Observer()
                handler = _DownloadEventHandler(self._schedule_file)
                observer.schedule(handler, str(watch_path), recursive=False)
                observer.daemon = True
                observer.start()
                self._observer = observer
                self._watching_dir = str(watch_path)
            except Exception as exc:
                self._last_error = f"无法监听目录 {cfg.watch_dir}: {exc}"
                self.stop()
            st = self.status()
            self.bus.publish("watcher_status", st)
            return st

    def stop(self) -> None:
        with self._lock:
            if self._observer:
                try:
                    self._observer.stop()
                    self._observer.join(timeout=3)
                except Exception:
                    pass
                self._observer = None
                self._watching_dir = None

    def shutdown(self) -> None:
        self.stop()
        self._pool.shutdown(wait=False)

    def _schedule_file(self, path: Path) -> None:
        ext = path.suffix.lower()
        if not ext or ext in TEMP_EXTS:
            return
        if ext not in IMAGE_EXTS and ext not in VIDEO_EXTS:
            return

        key = str(path.resolve()) if path.exists() else str(path)
        with self._lock:
            if key in self._inflight:
                return
            self._inflight.add(key)

        self._pool.submit(self._process_incoming_file, path, key, False)

    def _match_fingerprint(self, filename: str, preferred_skin_id: str) -> Optional[Tuple[str, str]]:
        """
        检查文件名中是否包含已注册的 POSE_<POSE_ID> 指纹。
        优先匹配当前皮肤，其次按所有皮肤顺序匹配。
        """
        tagged = re.search(r"FH_(\d{1,4})_([a-z0-9_-]+)", filename, re.I)
        if tagged:
            length, raw = int(tagged[1]), tagged[2].lower()
            sid, rest = raw[:length], raw[length:]
            for skin in self.storage.list_skins():
                if skin.skin_id.lower() == sid:
                    for pose in sorted(skin.poses, key=lambda p: -len(p.pose_id)):
                        tag = "_pose_" + pose.pose_id.lower()
                        if rest == tag or rest.startswith((tag + "_", tag + "-")):
                            return skin.skin_id, pose.pose_id
            return None
        matches = POSE_TAG_RE.findall(filename)
        if not matches:
            return None

        skins = self.storage.list_skins()
        # 优先当前皮肤
        skins.sort(key=lambda s: 0 if s.skin_id == preferred_skin_id else 1)

        for raw_tag in matches:
            tag_lower = raw_tag.lower()
            for skin in skins:
                # 优先精确匹配，其次前缀匹配（兼容 Flow 在后面拼随机后缀如 POSE_think_r1_1234）
                for pose in skin.poses:
                    if tag_lower == pose.pose_id.lower():
                        return skin.skin_id, pose.pose_id
                for pose in sorted(skin.poses, key=lambda p: len(p.pose_id), reverse=True):
                    pid = pose.pose_id.lower()
                    if tag_lower.startswith(pid + "_") or tag_lower.startswith(pid + "-"):
                        return skin.skin_id, pose.pose_id
        return None

    def _resolve_target(self, filename: str, fingerprint_only: bool) -> Optional[Tuple[str, str, str]]:
        """解析归档目标，返回 (skin_id, pose_id, route_reason)"""
        cfg = self.storage.get_config()
        fp = self._match_fingerprint(filename, cfg.active_slot.skin_id)
        if fp:
            return fp[0], fp[1], "fingerprint"
        if fingerprint_only or cfg.archive_policy == "fingerprint" or re.search(r"FH_\d+_", filename, re.I):
            return None

        # 兜底使用当前激活槽位
        if not cfg.active_slot.skin_id:
            return None
        skin = self.storage.get_skin(cfg.active_slot.skin_id)
        if not skin:
            return None
        if any(p.pose_id == cfg.active_slot.pose_id for p in skin.poses):
            return cfg.active_slot.skin_id, cfg.active_slot.pose_id, "active_slot"
        return None

    def _archive_single_file(self, src: Path, fingerprint_only: bool = False) -> Optional[Dict[str, Any]]:
        ext = src.suffix.lower()
        if ext in IMAGE_EXTS:
            kind = "image"
        elif ext in VIDEO_EXTS:
            kind = "video"
        else:
            return None

        target = self._resolve_target(src.name, fingerprint_only=fingerprint_only)
        if not target:
            return None

        skin_id, pose_id, route_reason = target
        if not fingerprint_only and not _wait_file_ready(src):
            if src.exists():
                raise RuntimeError(f"下载仍在写入或被占用：{src}")
            return None
        with self._archive_lock:
            current = self.storage.get_skin(skin_id)
            if not current or not any(p.pose_id == pose_id for p in current.poses):
                return None
            if not src.is_file():
                return None
            dest = self.storage.next_asset_path(skin_id, pose_id, kind, ext)
            stamp = fingerprint(src)
            copy_file(src, dest)
            if stamp != fingerprint(src):
                cleanup(dest)
                raise RuntimeError(f"复制时下载仍在变化：{src}")
            if route_reason == "fingerprint":
                cleanup(src, stamp)

        auto = False
        policy = self.storage.get_config().archive_policy
        # 视频选最新归档项，底图仅在未选择时自动选定
        with LOCK:
            skin = self.storage.get_skin(skin_id)
            if skin:
                for pose in skin.poses:
                    if pose.pose_id == pose_id:
                        if policy == "keep":
                            break
                        if kind == "video" and not pose.video_confirmed:
                            if pose.selected_video and not (dest.parent / pose.selected_video).is_file():
                                break
                            auto = True
                            pose.selected_video = dest.name
                        elif kind == "image" and not pose.selected_image and not pose.image_confirmed:
                            pose.selected_image = dest.name
                        self.storage.save_skin(skin)
                        break

        event_payload = {
            "skin_id": skin_id,
            "pose_id": pose_id,
            "kind": kind,
            "filename": dest.name,
            "original_name": src.name,
            "route_reason": route_reason,
        }
        self.bus.publish("asset_archived", event_payload)

        # 若开启“下载视频后自动按默认参数预览转码”
        cfg = self.storage.get_config()
        if auto and cfg.auto_transcode_on_video:
            self.trigger_background_transcode(skin_id, pose_id, dest.name)

        return event_payload

    def _process_incoming_file(self, path: Path, key: str, fingerprint_only: bool) -> None:
        try:
            self._archive_single_file(path, fingerprint_only=fingerprint_only)
        except Exception as exc:
            self.bus.publish("watcher_error", {"file": path.name, "error": str(exc)})
        finally:
            with self._lock:
                self._inflight.discard(key)

    def scan_history_fingerprints(self) -> Dict[str, Any]:
        """扫描下载目录历史未归档文件（仅按已注册 POSE_<POSE_ID> 指纹匹配）"""
        cfg = self.storage.get_config()
        watch_path = Path(cfg.watch_dir)
        if not watch_path.exists():
            raise FileNotFoundError(f"下载目录不存在: {cfg.watch_dir}")

        archived: List[Dict[str, Any]] = []
        errors: List[str] = []
        for entry in sorted(watch_path.iterdir()):
            if not entry.is_file():
                continue
            ext = entry.suffix.lower()
            if ext in TEMP_EXTS or (ext not in IMAGE_EXTS and ext not in VIDEO_EXTS):
                continue
            try:
                res = self._archive_single_file(entry, fingerprint_only=True)
                if res:
                    archived.append(res)
            except Exception as exc:
                errors.append(f"{entry.name}: {exc}")

        return {"archived_count": len(archived), "archived": archived, "errors": errors}

    def trigger_background_transcode(self, skin_id: str, pose_id: str, video_filename: str) -> None:
        """在后台线程触发一次自动预览转码并广播进度"""
        cfg = self.storage.get_config()
        skin = self.storage.get_skin(skin_id)
        pose = next((p for p in (skin.poses if skin else []) if p.pose_id == pose_id), None)
        if not pose or pose.selected_video != video_filename:
            return
        params = pose.chroma_override or cfg.default_chroma
        dirs = self.storage.get_pose_dirs(skin_id, pose_id, create=True)
        payload = {"skin_id":skin_id, "pose_id":pose_id, "video":video_filename}

        check = encode_guard(self.storage, skin_id, pose, dirs["step2_videos"] / video_filename, cfg)

        def encode(progress):
            self.bus.publish("transcode_started", payload)
            try:
                check()
                result = transcode_pose_video(
                    cfg.ffmpeg_path, dirs["step2_videos"] / video_filename, dirs["processed"],
                    pose_id, params, anchor=pose.anchor, layout_mode=pose.layout_mode, progress=progress)
            except Exception as exc:
                event = "sync_pending" if isinstance(exc, TargetBusy) else "transcode_error"
                self.bus.publish(event, {**payload, "error":str(exc)})
                raise
            self.bus.publish("transcode_done", {**payload, "webm_size_bytes":result["webm_size_bytes"]})
            return result

        queue.submit_current(self.storage, skin_id, pose_id, video_filename, "auto", encode)
