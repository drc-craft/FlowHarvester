"""FFmpeg discovery, duration probe and single-frame sampling."""
import re
import shutil
import subprocess
from pathlib import Path
from typing import Dict, Optional


def check_ffmpeg(ffmpeg_path: str = "ffmpeg") -> Dict[str, object]:
    """检测 FFmpeg 是否可用并返回首行版本信息"""
    exe = ffmpeg_path.strip() or "ffmpeg"
    resolved = shutil.which(exe) if not Path(exe).is_file() else exe
    if not resolved:
        return {"ok": False, "path": exe, "version": "", "error": f"未找到 FFmpeg: {exe}"}
    try:
        proc = subprocess.run(
            [resolved, "-version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
        )
        if proc.returncode != 0:
            return {"ok": False, "path": resolved, "version": "", "error": proc.stderr.strip()[:200]}
        first_line = (proc.stdout.splitlines() or [""])[0].strip()
        return {"ok": True, "path": resolved, "version": first_line, "error": ""}
    except Exception as exc:
        return {"ok": False, "path": exe, "version": "", "error": str(exc)}


def probe_video_duration(ffmpeg_path: str, video_path: Path) -> Optional[float]:
    return probe_video_timing(ffmpeg_path, video_path)[0]


def probe_video_timing(ffmpeg_path: str, video_path: Path) -> tuple[Optional[float], Optional[float]]:
    """Read duration and nominal source FPS in one metadata-only FFmpeg invocation."""
    try:
        proc = subprocess.run(
            [ffmpeg_path, "-hide_banner", "-i", str(video_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr)
        if not m:
            return None, None
        hours, mins, secs = int(m.group(1)), int(m.group(2)), float(m.group(3))
        fps = re.search(r"Video:[^\n]*?([0-9]+(?:\.[0-9]+)?) fps\b", proc.stderr)
        return hours * 3600.0 + mins * 60.0 + secs, float(fps[1]) if fps else None
    except Exception:
        return None, None


def extract_video_frame_png(ffmpeg_path: str, video_path: Path, timestamp: float = 0.2) -> bytes:
    """从原始视频抽取单帧 PNG 字节，供前端吸管取色使用"""
    if not video_path.exists():
        raise FileNotFoundError(f"视频文件不存在: {video_path}")

    ts = max(0.0, float(timestamp))
    cmd = [
        ffmpeg_path,
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{ts:.3f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-f",
        "image2pipe",
        "-vcodec",
        "png",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=20)
    if proc.returncode != 0 or not proc.stdout:
        cmd_fallback = [
            ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "pipe:1",
        ]
        proc = subprocess.run(cmd_fallback, capture_output=True, timeout=20)
        if proc.returncode != 0 or not proc.stdout:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"抽取视频截帧失败: {err}")
    return proc.stdout
