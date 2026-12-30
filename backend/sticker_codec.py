"""Bounded, disk-backed conversion of one installed transparent VP9 action."""
import os
import subprocess

from PIL import Image

from .media_probe import probe_video_duration

MIB = 1024 ** 2
LIMITS = {"gif": MIB, "webm": 256 * 1024, "webp": None}
FPS = 20


class StickerError(ValueError):
    pass


def run(exe, folder, *args):
    try:
        subprocess.run([exe, "-nostdin", "-y", "-v", "error", "-filter_threads", "1",
                        "-filter_complex_threads", "1", "-threads", "2", *args],
                       cwd=folder, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=75, check=True)
    except FileNotFoundError as exc:
        raise StickerError("未找到 FFmpeg，请检查设置中的路径") from exc
    except subprocess.TimeoutExpired as exc:
        raise StickerError("表情包编码超时，请选用较短的动作") from exc
    except subprocess.CalledProcessError as exc:
        raise StickerError("转换失败，请检查透明 WebM 和 FFmpeg 的 libvpx、调色板及 WebP 支持") from exc


def decode(exe, source, folder, telegram):
    # Release installed files before decoding so a new batch can replace them.
    with source.open("rb") as src, (folder / "in.webm").open("wb") as dst:
        length = os.fstat(src.fileno()).st_size
        if length > 64 * MIB:
            raise StickerError("单个源文件不能超过 64 MiB")
        while length:
            chunk = src.read(min(MIB, length))
            if not chunk:
                raise StickerError("媒体已更改，请重试")
            dst.write(chunk)
            length -= len(chunk)
    count = 3 * FPS if telegram else 15 * FPS
    run(exe, folder, "-protocol_whitelist", "file", "-f", "matroska", "-max_pixels", "2097152",
        "-c:v", "libvpx-vp9", "-i", "in.webm", "-map", "0:v:0", "-an", "-map_metadata", "-1",
        "-vf", f"setpts=PTS-STARTPTS,fps={FPS},format=rgba", "-frames:v", str(count + 1),
        "-threads", "1", "-compression_level", "1", "frame%04d.png")
    frames = sorted(folder.glob("frame*.png"))
    if len(frames) > count and not telegram:
        raise StickerError("GIF 和 WebP 仅支持 15 秒以内的动作")
    if not frames:
        raise StickerError("没有解码出有效帧")
    return frames[:count], len(frames) > count


def bounds(frames):
    union = None
    transparent = False
    for path in frames:
        with Image.open(path) as im:
            alpha = im.getchannel("A")
            transparent |= alpha.getextrema()[0] < 255
            box = alpha.point(lambda a: 255 if a >= 8 else 0).getbbox()
            if box and union:
                union = (min(box[0], union[0]), min(box[1], union[1]),
                         max(box[2], union[2]), max(box[3], union[3]))
            elif box:
                union = box
    if not union or not transparent:
        raise StickerError("未检测到透明背景或可见主体，请检查源动作的 Alpha 通道")
    return union


def compose(frames, folder, size, tight, white):
    union = bounds(frames)
    with (folder / "frames.rgba").open("wb") as raw:
        for path in frames:
            with Image.open(path) as im:
                if tight:
                    im = im.crop(union)
                ratio = size * (0.92 if tight else 1) / max(im.size)
                dims = tuple(max(1, round(x * ratio)) for x in im.size)
                # Pillow resamples RGBA in premultiplied form to avoid dark fringes.
                scaled = im.resize(dims, Image.Resampling.LANCZOS)
                canvas = Image.new("RGBA", (size, size), "white" if white else (0, 0, 0, 0))
                canvas.alpha_composite(scaled, tuple((size - n) // 2 for n in dims))
                raw.write(canvas.tobytes())
            path.unlink()


def attempts(fmt):
    if fmt == "gif":
        for fps, colors in [(20, 256), (15, 224), (12, 192), (10, 128), (8, 96)]:
            graph = (f"fps={fps},split[a][b];[a]palettegen=max_colors={colors}:reserve_transparent=1"
                     "[p];[b][p]paletteuse=dither=sierra2_4a:alpha_threshold=128")
            yield fps, ["-filter_complex", graph, "-loop", "0"]
    elif fmt == "webm":
        for fps, rate, crf in [(20, 620, 26), (20, 440, 34), (15, 300, 41), (10, 180, 48)]:
            yield fps, ["-vf", f"fps={fps}", "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p",
                        "-auto-alt-ref", "0", "-deadline", "good", "-cpu-used", "4",
                        "-b:v", f"{rate}k", "-crf", str(crf)]
    else:
        yield FPS, ["-c:v", "libwebp_anim", "-quality", "90", "-loop", "0"]


def measure(exe, path, fmt, size):
    if fmt == "webm":
        duration = probe_video_duration(exe, path)
        if not duration or duration > 3:
            raise StickerError("无法确认 WebM 时长在 3 秒内")
        return duration
    with Image.open(path) as im:
        if im.size != (size, size):
            raise StickerError("输出尺寸异常")
        ms = 0
        for n in range(im.n_frames):
            im.seek(n)
            im.load()
            ms += im.info.get("duration", 0)
        return ms / 1000


def render(exe, source, folder, fmt, size, tight, white):
    frames, trimmed = decode(exe, source, folder, fmt == "webm")
    compose(frames, folder, size, tight, white)
    output = folder / ("out." + fmt)
    limit = LIMITS[fmt]
    best = None
    for step, (fps, options) in enumerate(attempts(fmt)):
        run(exe, folder, "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{size}x{size}",
            "-framerate", str(FPS), "-i", "frames.rgba", "-map_metadata", "-1", "-map_chapters",
            "-1", "-an", "-threads", "2", *options, "-fflags", "+bitexact", "-flags:v",
            "+bitexact", output.name)
        length = output.stat().st_size
        if length > 16 * MIB:
            continue
        if best is None or length < len(best):
            best = output.read_bytes()
            info = dict(size=size, seconds=measure(exe, output, fmt, size), bytes=length,
                        limit=limit, ok=not limit or length <= limit, fps=fps,
                        trimmed=trimmed, reduced=step > 0)
        if not limit or length <= limit:
            break
    if not best:
        raise StickerError("单张表情超过 16 MiB，请缩短动作或减小尺寸")
    return best, info
