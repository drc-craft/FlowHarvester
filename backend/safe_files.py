"""Short-lived handles, same-volume commits and best-effort private cleanup."""
import json
import logging
import os
import shutil
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from queue import Queue

log = logging.getLogger(__name__)
deferred = Queue()
# Serialize only related jobs. No open lock files on the desktop assets.
_locks = [threading.RLock() for _ in range(97)]


def job_lock(path):
    return _locks[hash(Path(path).resolve()) % len(_locks)]


class TargetBusy(Exception):
    def __init__(self, path):
        self.path = Path(path)
        super().__init__(f"无法替换 {path}，文件正被占用或无写权限。请释放占用或检查权限后重试同步。")


def retry(action, target):
    for pause in (0.15, 0.225, 0.3375, 0.4, 0.4, None):
        try:
            return action()
        except OSError as exc:
            if not isinstance(exc, PermissionError) and getattr(exc, "winerror", None) != 32:
                raise
            if pause is None:
                raise TargetBusy(target) from exc
            time.sleep(pause)


def _remove(path, identity):
    try:
        if identity is not None and fingerprint(path) != identity:
            return  # Never delete a newer download reusing the same name.
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    except FileNotFoundError:
        pass


def fingerprint(path):
    st = path.stat()
    return st.st_ino, st.st_mtime_ns, st.st_size


def cleanup(path, identity=None, attempt=0):
    try:
        _remove(path, identity)
    except OSError as exc:
        log.warning("清理延后 %s (%s)", path, exc)
        if attempt < 8:
            deferred.put((path, identity, attempt + 1))


def _cleaner():
    while True:
        item = deferred.get()
        time.sleep(min(30, 2 ** item[2]))
        cleanup(*item)
        deferred.task_done()


threading.Thread(target=_cleaner, daemon=True, name="fh_cleanup").start()


@contextmanager
def scratch():
    root = Path(tempfile.mkdtemp(prefix="fh_chroma_"))
    try:
        yield root
    finally:
        cleanup(root)


def verify(path):
    if not path.is_file() or not path.stat().st_size:
        raise FileNotFoundError(f"产物不存在或为空：{path}")


@contextmanager
def atomic_output(dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.stem}.tmp_{uuid.uuid4().hex}{dst.suffix}")
    try:
        yield tmp
        verify(tmp)
        retry(lambda: os.replace(tmp, dst), dst)
    finally:
        cleanup(tmp)


def write_json(dst, data):
    with atomic_output(dst) as tmp:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def copy_file(src, dst):
    verify(src)
    with atomic_output(dst) as tmp:
        retry(lambda: shutil.copyfile(src, tmp), src)
        if tmp.stat().st_size != src.stat().st_size:
            raise IOError(f"复制不完整：{src}")


@contextmanager
def commit_files(pairs):
    """Rollback installed members if another destination or the manifest fails."""
    backups, installed = {}, []
    try:
        for src, _ in pairs:
            verify(src)
        for src, dst in pairs:
            if dst.exists():
                backup = dst.with_name(f".{dst.name}.{uuid.uuid4().hex}.bak")
                backups[dst] = backup
                retry(lambda: shutil.copyfile(dst, backup), dst)
            copy_file(src, dst)
            installed.append(dst)
            verify(dst)
        yield
    except Exception as original:
        failures = []
        for dst in reversed(installed):
            # 先移出清理集合。即使恢复失败，也要留下这份备份并继续恢复其余文件。
            backup = backups.pop(dst, None)
            try:
                if backup:
                    retry(lambda: os.replace(backup, dst), dst)
                else:
                    retry(lambda: dst.unlink(missing_ok=True), dst)
            except (OSError, TargetBusy) as error:
                failures.append(f"{dst}（备份 {backup or '无'}）：{error}")
        if failures:
            raise RuntimeError(f"提交失败：{original}。回滚未完成，请人工恢复：" + "；".join(failures)) from original
        raise
    finally:
        for backup in backups.values():
            cleanup(backup)


def commit_json(changes):
    """先准备所有文档，再按顺序安装。每个目标仍在其自身卷内原子替换。"""
    with scratch() as root:
        pairs = []
        for index, (path, data) in enumerate(changes.items()):
            source = root / f"{index}.json"
            write_json(source, data)
            pairs.append((source, path))
        with commit_files(pairs):
            pass
