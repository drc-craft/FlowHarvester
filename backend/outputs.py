"""Only complete, validated batches are eligible for installation or retry."""
import json
import logging
import re
import uuid
from functools import cache
from threading import Lock
from pathlib import Path

from .safe_files import TargetBusy, cleanup, fingerprint, commit_files, copy_file, job_lock, verify, write_json


def pending_job(folder):
    marker = folder / ".pending.json"
    try:
        name = json.loads(marker.read_text(encoding="utf8"))["job"]
    except FileNotFoundError:
        return None
    if not re.fullmatch(r"\.job_[0-9a-f]{32}", name):
        raise ValueError("暂存批次异常")
    job = folder / name
    return job if job.is_dir() else None


def install(folder, pose_id):
    with job_lock(folder):
        job = pending_job(folder)
        if not job:
            return
        marker = folder / ".pending.json"
        stamp = fingerprint(marker)
        names = [pose_id + ".webm", pose_id + "_hitmask.png"]
        if (job / "build.json").exists() or json.loads(marker.read_text("utf8")).get("build"):
            names.append("build.json")
        with commit_files([(job / n, folder / n) for n in names]):
            pass
        preview = pose_id + "_preview.png"
        try:
            copy_file(job / preview, folder / preview)
        except (OSError, TargetBusy) as exc:
            logging.warning("正式视频与掩码已安装，参考图未更新：%s", exc)
        cleanup(job)
        cleanup(marker, stamp)


@cache
def _encoder_lock(folder):
    # Queue competing encodes, never readers of the last completed pair.
    return Lock()


def generate(encoder, ffmpeg_path, input_video, output_dir, pose_id, params):
    with _encoder_lock(output_dir.resolve()):
        job = output_dir / (".job_" + uuid.uuid4().hex)
        try:
            result = encoder(ffmpeg_path, input_video, job, pose_id, params)
            if "build" in result:
                verify(job / "build.json")
            for key in ("webm_path", "hitmask_path"):
                verify(Path(result[key]))
        except Exception:
            cleanup(job)
            raise

        # Only the short commit exchanges files read by Publish.
        with job_lock(output_dir):
            try:
                old = pending_job(output_dir)
                write_json(output_dir / ".pending.json", {"job": job.name, "build": "build" in result})
            except Exception:
                cleanup(job)
                raise
            if old:
                cleanup(old)
            install(output_dir, pose_id)
        for key in ("webm_path", "hitmask_path", "preview_path"):
            result[key] = str(output_dir / Path(result[key]).name)
        return result
