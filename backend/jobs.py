"""进程内唯一编码工作线程。归档、发布与安装重试不占队列。"""
from concurrent.futures import ThreadPoolExecutor
from threading import RLock
from uuid import uuid4

from .safe_files import TargetBusy


class SerialJobs:
    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fh_encode")
        self.previews = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fh_preview")
        self.lock = RLock()
        self.records = {}
        self.latest_preview = None

    def submit(self, sid, pid, video, origin, work, on_done=None):
        ident = uuid4().hex
        info = dict(id=ident, skin_id=sid, pose_id=pid, video=video, origin=origin,
                    status="queued", progress=0)

        def update(**changes):
            with self.lock:
                info.update(changes)

        def report(percent):
            if origin == "preview" and self.latest_preview != ident:
                raise RuntimeError("预览已被替代")
            update(progress=percent)

        def run():
            update(status="running")
            try:
                result = work(report)
            except TargetBusy as exc:
                update(status="pending", error=str(exc))
                raise
            except Exception as exc:
                update(status="failed", error=str(exc))
                raise
            update(status="done", progress=100)
            return result

        def release(future):
            # Failed futures retain tracebacks and potentially every decoded frame.
            with self.lock:
                if ident not in self.records:
                    return
                if future.cancelled():
                    info.update(status="cancelled")
                args = self.records[ident][2] if info["status"] in ("failed", "cancelled") else None
                self.records[ident] = (info, None, args)
                completed = [k for k, (_, f, _) in self.records.items() if f is None]
                for key in completed[:-30]:
                    del self.records[key]

        with self.lock:
            pool = self.pool
            if origin == "preview":
                self.latest_preview = ident
                pool = self.previews
                for old, waiting, _ in list(self.records.values()):
                    if waiting and old["origin"] == "preview" and old["status"] == "queued":
                        waiting.cancel()
            future = pool.submit(run)
            self.records[ident] = (info, future, (sid, pid, video, origin, work, on_done))
            future.add_done_callback(release)
            if on_done:
                future.add_done_callback(on_done)
            return ident, future

    def submit_current(self, store, sid, *args):
        from .manifest import LOCK
        from .storage import MissingSkin
        with LOCK:
            if not store.get_skin(sid):
                raise MissingSkin("角色已删除")
            return self.submit(sid, *args)

    def forget(self, sid):
        # Called under lock after checking that all jobs have finished.
        for key, (info, _, _) in list(self.records.items()):
            if info["skin_id"] == sid:
                del self.records[key]

    def snapshot(self):
        with self.lock:
            return [dict(info) for info, _, _ in self.records.values()]

    def cancel(self, ident):
        with self.lock:
            if ident not in self.records:
                return False
            info, future, _ = self.records[ident]
            if info["status"] != "queued" or not future.cancel():
                return False
            info.update(status="cancelled")
            return True

    def retry(self, ident):
        with self.lock:
            if ident not in self.records:
                return None
            info, _, args = self.records[ident]
            if info["origin"] == "preview" or info["status"] not in ("failed", "cancelled"):
                return None
            info.update(status="retried")
            new_id, _ = self.submit(*args)
            return new_id


def encode_guard(store, sid, pose, source, cfg):
    from .safe_files import fingerprint
    stamp = fingerprint(source)

    def signature(p, config):
        return (p.selected_video, p.anchor, p.layout_mode, p.chroma_override or config.default_chroma,
                config.workspace_dir, config.ffmpeg_path)

    expected = signature(pose, cfg)

    def check():
        skin = store.get_skin(sid)
        latest = next((p for p in skin.poses if p.pose_id == pose.pose_id), None) if skin else None
        if not latest or signature(latest, store.get_config()) != expected or fingerprint(source) != stamp:
            raise RuntimeError("选片或参数已变化，请重新提交")

    return check


queue = SerialJobs()
