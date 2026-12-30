from __future__ import annotations

import hashlib
import math
import subprocess
from functools import partial
from io import BytesIO
from pathlib import Path
from typing import Dict, List, Tuple

import cv2
import numpy as np
from PIL import Image

from .chroma import (
    _hex_to_rgb_array, chroma_unmix_rgba, detect_bottom_white_ledge,
    normalize_frames_to_square, sample_screen_bg, track_screen,
)

from .media_probe import probe_video_duration, probe_video_timing
from .models import ChromaParams
from .frame_store import Frames
from .outputs import generate
from .safe_files import scratch, atomic_output, fingerprint, write_json


def _smooth(frame, previous, strength):
    alpha = frame[..., 3].astype(np.float32)
    if previous is None:
        return alpha
    rgb, prior = previous
    diff = cv2.absdiff(frame[..., :3], rgb).max(axis=2).astype(np.float32)
    motion = np.clip((diff - 6) / 28, 0, 1)
    jump = np.clip((np.abs(alpha - prior) - 85) / 70, 0, 1)
    keep = strength * (1 - motion) * (1 - .85 * jump)
    return keep * prior + (1 - keep) * alpha


def stabilize_temporal_alpha(rgba_arrays, strength=.65, *, root=None, progress=lambda _: None):
    """Forward alpha on scratch disk, one backward accumulator. Consume each RGBA once."""
    if root is None:
        with scratch() as tmp:
            return list(stabilize_temporal_alpha(rgba_arrays, strength, root=tmp))

    paths = []
    previous = None
    for i, image in enumerate(rgba_arrays):
        path = root / f"key_{i}.png"
        frame = np.asarray(image, dtype=np.uint8)
        Image.fromarray(frame).save(path, compress_level=1)
        paths.append(path)
        if strength > 0:
            alpha = _smooth(frame, previous, strength)
            alpha.tofile(path.with_suffix(".alpha"))
            previous = frame[..., :3], alpha

    previous = None
    for i in reversed(range(len(paths))):
        progress(55 + 10 * (len(paths)-i) // len(paths))
        path = paths[i]
        with Image.open(path) as image:
            frame = np.array(image)
        if strength > 0 and len(paths) > 1:
            alpha = _smooth(frame, previous, strength)
            previous = frame[..., :3], alpha
            a = np.fromfile(path.with_suffix(".alpha"), np.float32).reshape(alpha.shape)
            a = .5 * (a + alpha)
            blurred = cv2.GaussianBlur(a, (3, 3), .65)
            a = np.where((a > 6) & (a < 246), .65*a + .35*blurred, a)
            frame[..., 3] = np.clip((a - 8) * (255 / 241), 0, 255)
        else:
            a = frame[..., 3]
            a[a < 10] = 0
            a[a > 250] = 255
        if strength > 0:
            path.with_suffix(".alpha").unlink()
        frame[frame[..., 3] == 0] = 0
        Image.fromarray(frame).save(path, compress_level=1)
    return Frames(root, paths)


def trim_loop_deadzone(frames: List[Image.Image], trim_ratio: float = 0.24) -> Tuple[List[Image.Image], int, int]:
    """自动修剪 Veo/Flow 视频开头和结尾静止不动的定格帧及接缝重复帧"""
    n = len(frames)
    if trim_ratio <= 0.0:
        return frames, 0, 0
    if n < 18:
        return (frames[:-1] if n > 12 else frames), 0, (1 if n > 12 else 0)

    small = np.empty((n, 160, 160, 4), np.uint8)
    for i, frm in enumerate(frames):
        small[i] = frm.resize((160, 160), Image.Resampling.BILINEAR)
    active_mask = np.max(small[:, :, :, 3], axis=0) > 20.0
    if np.count_nonzero(active_mask) < 50:
        return frames[:-1], 0, 1

    diffs = (cv2.absdiff(small[i], small[i-1]).max(axis=-1) for i in range(1, n))
    step_speed = np.array([float(np.mean(d[active_mask])) for d in diffs], dtype=np.float32)

    peak_speed = float(np.percentile(step_speed, 85))
    if peak_speed < 0.35:
        return frames[:-1], 0, 1

    thresh = peak_speed * trim_ratio
    max_head_trim = n // 3
    max_tail_trim = n // 3

    head_cut = 0
    while head_cut < max_head_trim and step_speed[head_cut] < thresh:
        head_cut += 1

    tail_cut = 0
    while tail_cut < max_tail_trim and step_speed[n - 2 - tail_cut] < thresh:
        tail_cut += 1

    head_cut = max(0, head_cut - 1)
    tail_cut = max(0, tail_cut - 1)

    start_idx = head_cut
    end_idx = n - tail_cut

    if end_idx - start_idx < 16:
        return frames[:-1], 0, 1

    seam_diff = float(np.mean(np.max(cv2.absdiff(small[end_idx - 1], small[start_idx]), axis=-1)[active_mask]))
    if seam_diff < max(thresh * 0.9, float(np.median(step_speed)) * 0.75) and (end_idx - start_idx) > 16:
        end_idx -= 1
        tail_cut += 1

    return frames[start_idx:end_idx], head_cut, tail_cut


def find_loop_cuts(frames: List[Image.Image], fade_len: int = 1) -> Tuple[int, int]:
    """在初裁序列的首尾各四分之一中匹配姿态和有向速度，返回两端裁帧数。"""
    n = len(frames)
    if n < 4:
        return 0, 0
    count = n // 4

    def features(group: List[Image.Image]) -> np.ndarray:
        small = np.stack([np.asarray(f.resize((48, 48), Image.Resampling.BILINEAR),
                                     dtype=np.float32) for f in group])
        small[..., :3] *= small[..., 3:] / 255
        return small.reshape(len(group), -1)

    head = features(frames[:count + 1])
    tail = features(frames[-count - 1:])
    velocities = np.diff(tail, axis=0)
    best = (float("inf"), 0, 0)
    for i in range(count):
        pose_diff = np.mean(np.abs(tail[1:] - head[i]), axis=1)
        speed_diff = np.mean(np.abs(velocities - (head[i + 1] - head[i])), axis=1)
        scores = pose_diff + 0.75 * speed_diff
        # 同分时取最早的归位帧，去掉尾部定格。
        j = int(scores.argmin())
        best = min(best, (float(scores[j]), i, j))
    _, start, j = best
    end_cut = count - 1 - j
    # 尽量使匹配帧位于叠化中心，受素材两端可用帧数限制。
    # 不为补足叠化窗口重新引入尾部定格。速度以缩略图通道的平均变化计。
    tail_speed = np.mean(np.abs(velocities), axis=1)
    available = end_cut
    while available and tail_speed[j + available] < 0.15:
        available -= 1
    extra = min(fade_len - 1, start + available)
    before = min(start, max(extra // 2, extra - available))
    return start - before, end_cut - (extra - before)


def _fade_length(n: int, fps: int, duration: float) -> int:
    return min(max(1, round(fps * duration)), n // 2)


def apply_seamless_loop(
    frames: List[Image.Image], loop_mode: str, fps: int, crossfade_duration: float = 0.25,
    *, already_cut: bool = False,
) -> List[Image.Image]:
    """正倒放或按指定时长在预乘 Alpha 空间叠化。"""
    n = len(frames)
    if n < 2 or loop_mode == "none":
        return frames

    if loop_mode == "pingpong":
        return frames + frames[-2:0:-1] if n >= 6 else frames

    if loop_mode in ("crossfade", "auto_seamless"):
        if loop_mode == "auto_seamless" and not already_cut:
            start, end_cut = find_loop_cuts(frames, _fade_length(n, fps, crossfade_duration))
            frames = frames[start:n - end_cut]
            n = len(frames)
        fade_len = _fade_length(n, fps, crossfade_duration)
        body = frames[fade_len : n - fade_len]
        blended: List[Image.Image] = []
        for k in range(fade_len):
            t = (k + 1) / float(fade_len + 1)
            tail_arr = np.array(frames[n - fade_len + k], dtype=np.float32)
            head_arr = np.array(frames[k], dtype=np.float32)
            ta = tail_arr[:, :, 3:4] / 255.0
            ha = head_arr[:, :, 3:4] / 255.0
            out_a = ta * (1.0 - t) + ha * t
            safe_a = np.maximum(out_a, 1e-4)
            out_rgb = (tail_arr[:, :, :3] * ta * (1.0 - t) + head_arr[:, :, :3] * ha * t) / safe_a
            mix = np.rint(np.dstack([out_rgb, out_a * 255.0])).clip(0, 255).astype(np.uint8)
            mix[mix[:, :, 3] == 0] = [0, 0, 0, 0]
            blended.append(Image.fromarray(mix, mode="RGBA"))
        return body + blended

    return frames


def save_union_hitmask(
    frames: List[Image.Image],
    out_mask_path: Path,
    size: int = 256,
    threshold: int = 32,
) -> Dict[str, object]:
    """按最终序列统计 18% 占用率，五帧以内采用并集，再开运算去噪。"""
    hits = np.zeros((size, size), dtype=np.uint32)
    required = max(1, math.ceil(len(frames) * 0.18))
    union_alpha = np.zeros((size, size), dtype=np.uint8)
    for frm in frames:
        resized_a = frm.getchannel("A").resize((size, size), Image.Resampling.BILINEAR)
        alpha = np.asarray(resized_a)
        hits += alpha >= threshold
        np.maximum(union_alpha, alpha, out=union_alpha)

    binary = (hits >= required).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, kernel)
    mask_rgba = np.zeros((size, size, 4), dtype=np.uint8)
    mask_rgba[:, :, :3] = 255
    mask_rgba[:, :, 3] = binary

    with atomic_output(out_mask_path) as tmp_mask:
        Image.fromarray(mask_rgba, mode="RGBA").save(tmp_mask, format="PNG", optimize=True)

    return {
        "hitmask_size": size,
        "min_frames": required,
        "opaque_pixels": int(np.count_nonzero(binary)),
        "opaque_ratio": round(float((binary == 255).mean()), 4),
        "alpha_max": int(union_alpha.max()),
        "alpha_min": int(union_alpha.min()),
    }


def transcode_pose_video(ffmpeg_path, input_video, output_dir, pose_id, params, *,
                         anchor=None, layout_mode=None, progress=lambda _: None):
    mode = layout_mode or ("anchor" if anchor else "legacy")
    encoder = partial(_encode, anchor=anchor or "center", layout_mode=mode, progress=progress)
    return generate(encoder, ffmpeg_path, input_video, output_dir, pose_id, params)


class _Keyer:
    """Shared sampling and canvas rules for full sequences and sparse previews."""

    def __init__(self, pose_id, params, anchor, mode):
        self.stem, self.params = pose_id.lower(), params
        self.anchor = anchor if mode == "anchor" else None
        if self.anchor:
            self.effective = anchor
        elif self.stem.startswith("peek_bottom") or self.stem == "peek":
            self.effective = "bottom_edge"
        elif self.stem in {"edge_peek", "peek_side", "dock_peek_left"}:
            self.effective = "left_edge"
        else:
            self.effective = "center"
        self.bg = _hex_to_rgb_array(params.key_color)
        self.crop = 0

    def frames(self, paths, progress=lambda _: None):
        p = self.params
        dynamic = p.auto_sample_bg and p.sample_mode == "dynamic"
        for idx, path in enumerate(paths):
            with Image.open(path) as im:
                rgb = np.asarray(im.convert("RGB"), dtype=np.uint8)
            path.unlink()
            if not idx and self.effective == "bottom_edge":
                self.crop = detect_bottom_white_ledge(rgb)
            if self.crop:
                rgb = rgb[:-self.crop]
            if not idx:
                if dynamic:
                    self.bg = track_screen(rgb, self.bg, self.bg, self.effective, initial=True)
                elif p.auto_sample_bg:
                    self.bg = sample_screen_bg(rgb, self.bg)
                self.reference = self.bg.copy()
            elif dynamic:
                self.bg = track_screen(rgb, self.bg, self.reference, self.effective)
            progress(10 + 45 * idx // len(paths))
            yield chroma_unmix_rgba(rgb, self.bg, p.choke, p.despill_strength,
                                    p.protect_interior_color, p.interior_hole_min_area)

    def compose(self, frames, output, index):
        p = self.params
        return normalize_frames_to_square(
            frames, square_size=p.canvas_size, stem=self.stem, override_ratio=p.fill_ratio,
            is_peek_bottom=self.effective == "bottom_edge",
            is_side_peek=self.effective in ("left_edge", "right_edge"),
            foot_baseline_y=p.canvas_size // 2 * 2 - p.bottom_offset_px,
            scale_factor=p.scale_factor, anchor=self.anchor, offset_x_px=p.offset_x_px,
            output=output, preview_index=index,
        )


def fast_preview_frame(ffmpeg_path, source, pose_id, params, anchor, layout_mode, timestamp=0.0):
    """Seek independently, keeping the first retained frame for background sampling."""
    stamp = fingerprint(source)
    duration, fps = probe_video_timing(ffmpeg_path, source)
    start = params.trim_start
    if not duration or duration <= start + params.trim_end:
        raise RuntimeError("无法确定有效的预览区间")
    # Leave one source frame before the exclusive trim boundary, independent of export FPS.
    span = max(0, duration - params.trim_end - start - 1 / (fps or params.fps))
    target = round(min(max(start, timestamp), start + span), 6)
    times = sorted({target, *(round(start + span * i / 3, 6) for i in range(4))})
    keyer = _Keyer(pose_id, params, anchor, layout_mode)
    with scratch() as root:
        samples = {}
        for i, t in enumerate(times):
            path = root / f"sample_{i}.png"
            cmd = [ffmpeg_path, "-nostdin", "-v", "error", "-ss", f"{t:.6f}", "-i", str(source),
                   "-an", "-frames:v", "1", "-vf", "scale=w=-2:h='min(720,ih)'",
                   "-compression_level", "1", "-update", "1", str(path)]
            proc = subprocess.run(cmd, capture_output=True, timeout=20)
            if proc.returncode:
                raise RuntimeError("预览抽帧失败")
            # A seek beyond the last presentation timestamp can yield no image.
            if path.is_file():
                samples[t] = path
        if not samples:
            raise RuntimeError("没有可解码的视频帧")
        nearest = min(samples, key=lambda t: abs(t - target))
        index = list(samples).index(nearest)
        frames = list(keyer.frames(samples.values()))
        selected, ratio, layout = keyer.compose(frames, [], index)
        if fingerprint(source) != stamp:
            raise RuntimeError("预览期间源视频已变化")
        buffer = BytesIO()
        selected[0].save(buffer, format="PNG", compress_level=1)
        return {"png": buffer.getvalue(), "layout": {
            "fill_ratio": ratio, "effective_anchor": keyer.effective, "layout_mode": layout_mode,
            "canvas": list(selected[0].size), "layout": layout,
        }}


def preview_frame(ffmpeg, source, pose_id, params, anchor, mode, timestamp, progress):
    with scratch() as root:
        return _encode(ffmpeg, source, root, pose_id, params, anchor=anchor,
                       layout_mode=mode, progress=progress, preview_time=timestamp)


def _encode(
    ffmpeg_path: str,
    input_video: Path,
    output_dir: Path,
    pose_id: str,
    params: ChromaParams,
    *, anchor, layout_mode, progress, preview_time=None,
) -> Dict[str, object]:
    """
    6 步纯数学幕布精抠管线：
    1. FFmpeg 抽帧并限高 min(720, ih) + 探头白条裁切
    2. 四角真实幕布采样 + 纯数学色度解混 + 边缘去溢色
    3. 可选双向时序 Alpha 防闪烁滤波
    4. 自动寻缝模式先选取保留区间，再按联合包围盒和脚底基准线归一化
    5. 其他模式修剪首尾定格，按循环模式生成输出序列
    6. 高清 VP9 (crf=24) 编码与 256x256 时序 HitMask 生成
    """
    if not input_video.exists():
        raise FileNotFoundError(f"输入视频不存在: {input_video}")

    output_dir.mkdir(parents=True, exist_ok=True)
    webm_path = output_dir / f"{pose_id}.webm"
    hitmask_path = output_dir / f"{pose_id}_hitmask.png"
    preview_path = output_dir / f"{pose_id}_preview.png"

    stamp = fingerprint(input_video)
    with input_video.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    progress(3)
    keyer = _Keyer(pose_id, params, anchor, layout_mode)
    effective = keyer.effective
    with scratch() as tmp_dir:
        tmp_path = Path(tmp_dir)

        # 步骤 1：FFmpeg 按时间戳重采样抽帧，工作高度限 min(720, ih)
        extract_cmd = [ffmpeg_path, "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror", "-y"]
        if params.trim_start > 0:
            extract_cmd.extend(["-ss", f"{params.trim_start:.3f}"])
        extract_cmd.extend(["-i", str(input_video)])
        if params.trim_end > 0:
            total_dur = probe_video_duration(ffmpeg_path, input_video)
            if total_dur is not None:
                keep_dur = max(0.1, total_dur - params.trim_start - params.trim_end)
                extract_cmd.extend(["-t", f"{keep_dur:.3f}"])
        extract_cmd.extend([
            "-an",
            "-vf",
            f"fps={int(params.fps)},scale=w=-2:h='min(720,ih)'",
            str(tmp_path / "raw_%08d.png"),
        ])
        proc = subprocess.run(extract_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg 抽帧失败: {proc.stderr.strip()}")

        raw_files = sorted(tmp_path.glob("raw_*.png"))
        if not raw_files:
            raise RuntimeError("没有可解码的视频帧")

        # 步骤 2：四角采样 + 纯数学色度解混 + 边缘去溢色
        rgba_frames = stabilize_temporal_alpha(keyer.frames(raw_files, progress), params.smooth_strength,
                                               root=tmp_path, progress=progress)
        crop_bottom, reference, bg_rgb = keyer.crop, keyer.reference, keyer.bg
        total_raw_frames = len(rgba_frames)
        head_cut = tail_cut = 0
        if params.loop_mode == "auto_seamless":
            head_cut, tail_cut = find_loop_cuts(
                rgba_frames, _fade_length(total_raw_frames, params.fps, params.crossfade_duration)
            )
            rgba_frames = rgba_frames[head_cut:total_raw_frames - tail_cut]

        # 只用保留的动作确定自动循环的缩放范围。
        preview_index = None if preview_time is None else round(
            (preview_time - params.trim_start) * params.fps) - head_cut
        rgba_frames, used_ratio, layout_info = keyer.compose(rgba_frames, Frames(tmp_path), preview_index)

        if "union_bbox" not in layout_info:
            raise RuntimeError("未检测到有效主体，请检查幕布颜色")
        if preview_time is not None:
            # 原片时间对应的构图帧，超出寻缝区间时取最近保留帧。
            frame = rgba_frames[0]
            if fingerprint(input_video) != stamp:
                raise RuntimeError("预览期间源视频已变化")
            buffer = BytesIO()
            frame.save(buffer, format="PNG")
            return {"png": buffer.getvalue(), "layout": layout_info}

        if params.loop_mode != "auto_seamless":
            rgba_frames, head_cut, tail_cut = trim_loop_deadzone(rgba_frames, params.trim_ratio)
        final_frames = apply_seamless_loop(
            rgba_frames, params.loop_mode, params.fps, params.crossfade_duration, already_cut=True
        )

        progress(70)
        # 预览与碰撞掩码均取自实际编码序列。
        with atomic_output(preview_path) as tmp_preview:
            final_frames[0].save(tmp_preview, format="PNG", compress_level=1)

        mask_stats = save_union_hitmask(
            final_frames,
            hitmask_path,
            size=int(params.hitmask_size),
            threshold=int(params.hitmask_threshold),
        )
        if not mask_stats["opaque_pixels"]:
            raise RuntimeError("没有稳定的碰撞区域，请检查幕布主色、缩放、脚底偏移或降低 Mask Alpha 阈值")

        # 步骤 6：高清 VP9 (yuva420p) 编码
        size = final_frames[0].width
        for i, frm in enumerate(final_frames):
            frm.save(tmp_path / f"f_{i:08d}.png", compress_level=1)

        progress(82)
        with atomic_output(webm_path) as tmp_webm:
            enc_cmd = [
                ffmpeg_path,
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-xerror",
                "-y",
                "-framerate",
                str(int(params.fps)),
                "-i",
                str(tmp_path / "f_%08d.png"),
                "-c:v",
                "libvpx-vp9",
                "-pix_fmt",
                "yuva420p",
                "-b:v",
                "0",
                "-crf",
                str(int(params.crf)),
                "-auto-alt-ref",
                "0",
                "-an",
                str(tmp_webm),
            ]
            enc_proc = subprocess.run(enc_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
            if enc_proc.returncode != 0 or not tmp_webm.exists():
                raise RuntimeError(f"FFmpeg VP9 编码失败: {enc_proc.stderr.strip()}")

    if fingerprint(input_video) != stamp:
        raise RuntimeError("转码期间源视频已变化，未安装")
    build = {
        "pipeline_version": 3, "pose_id": pose_id,
        "source": {"filename": input_video.name, "size": stamp[2], "mtime_ns": str(stamp[1]),
                   "sha256": digest.hexdigest()},
        "params": params.model_dump(), "canvas": [size, size],
        "anchor": anchor, "effective_anchor": effective, "layout_mode": layout_mode,
        "union_bbox": layout_info["union_bbox"], "layout": layout_info,
        "crop_bottom_px": crop_bottom, "fill_ratio": used_ratio,
        "head_cut": head_cut, "tail_cut": tail_cut, "frames_output": len(final_frames),
        "background_first": reference.tolist(), "background_last": bg_rgb.tolist(),
    }
    write_json(output_dir / "build.json", build)
    progress(96)
    return {
        "build": build,
        "webm_path": str(webm_path),
        "hitmask_path": str(hitmask_path),
        "preview_path": str(preview_path),
        "webm_size_bytes": webm_path.stat().st_size,
        "hitmask_size_bytes": hitmask_path.stat().st_size,
        "sampled_bg_rgb": [round(float(x), 1) for x in bg_rgb] if bg_rgb is not None else [0.0, 255.0, 0.0],
        "used_fill_ratio": round(used_ratio, 3),
        "layout": layout_info,
        "frames_raw": total_raw_frames,
        "head_cut": head_cut,
        "tail_cut": tail_cut,
        "frames_output": len(final_frames),
        "mask_stats": mask_stats,
    }
