import asyncio
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from PIL import Image, ImageDraw

from backend import manifest, stickers, storage, sticker_codec
from backend.models import WorkbenchConfig
from backend.stickers import Export, export, listing, storage as store
from tests.test_library import request


FF = shutil.which("ffmpeg")


class Stickers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        data, mochi = root / "data", root / "MochiDesk"
        for change in (patch.object(storage, "DATA_DIR", data),
                       patch.object(storage, "CONFIG_FILE", data / "config.json"),
                       patch.dict(os.environ, MOCHIDESK_DIR=str(mochi)),
                       patch.object(tempfile, "tempdir", tmp.name)):
            change.start()
            self.addCleanup(change.stop)
        store.save_config(WorkbenchConfig(workspace_dir=str(root / "ws"), watch_dir=str(root / "dl"),
                                         mochidesk_dir=str(mochi)))
        store._skin_file_path("demo").write_text(json.dumps(dict(skin_id="demo", name="Demo",
            poses=[dict(pose_id="wave", title="挥手")])), "utf8")
        self.local = store.get_pose_dirs("demo", "wave")["processed"] / "wave.webm"
        self.local.write_bytes(b"invalid")
        target = manifest.path_for(mochi, "demo")
        self.pub = target.parent / "anims" / "idle.webm"
        self.pub.parent.mkdir(parents=True)
        self.pub.write_bytes(b"invalid")
        (self.pub.parent / "wave.webm").write_bytes(b"ignored")
        target.write_text(json.dumps(dict(id="demo", poses={
            p: dict(video=f"anims/{p}.webm") for p in ("wave", "idle")})), "utf8")

    def snapshot(self):
        return {p: (p.read_bytes(), p.stat().st_mtime_ns) if p.is_file() else None
                for p in self.root.rglob("*")}

    def generate(self):
        frames = []
        for i in range(32):
            im = Image.new("RGBA", (96, 96))
            x = 8 + i % 8 * 2
            ImageDraw.Draw(im).rectangle((x, 60, x+13, 77), fill="#ff6030")
            frames.append(im.tobytes())
        subprocess.run([FF, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s",
                        "96x96", "-r", "8", "-i", "-", "-f", "lavfi", "-i", "anullsrc",
                        "-shortest", "-metadata", "title=private-test", "-c:a", "libopus",
                        "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-auto-alt-ref", "0",
                        str(self.local)], input=b"".join(frames), check=True, timeout=30)
        shutil.copyfile(self.local, self.pub)

    def test_routes_and_limits(self):
        before = self.snapshot()
        path = "/api/skins/demo/stickers"
        for sid in ("..", "a:b", "x\\y", "NUL"):
            with self.assertRaises(HTTPException):
                listing(sid)
        for poses, code in [(["../wave"], 400), (["a:b"], 400), (["missing"], 404),
                            (["wave", "wave"], 400), ([], 422), (["a"]*25, 422)]:
            self.assertEqual(asyncio.run(request("POST", path, json.dumps(dict(poses=poses)).encode()))[0], code)
        with stickers.slot, self.assertRaises(HTTPException) as busy:
            export("demo", Export(poses=["wave"]))
        self.assertEqual(busy.exception.status_code, 429)
        with patch("backend.stickers.shutil.which", return_value=None), self.assertRaises(HTTPException) as err:
            export("demo", Export(poses=["wave"]))
        self.assertIn("未找到 FFmpeg", err.exception.detail)
        with patch.object(stickers, "render", return_value=(b"1234", {})), patch.object(stickers, "MAX_BYTES", 6):
            with self.assertRaisesRegex(HTTPException, "32 MiB"):
                export("demo", Export(poses=["wave", "idle"]))
        self.assertEqual(before, self.snapshot())

    @unittest.skipUnless(FF, "未找到 FFmpeg，无法实测透明编码")
    def test_formats(self):
        self.generate()
        before = self.snapshot()
        items = listing("demo")["items"]
        self.assertEqual([(x["id"], x["published"]) for x in items], [("wave", False), ("idle", True)])
        for fmt, size in [("gif", 240), ("webm", 512), ("webp", 360)]:
            response = export("demo", Export(poses=["wave"], format=fmt))
            info, = json.loads(response.headers["X-Sticker-Report"])
            data = response.body
            self.assertEqual(info["bytes"], len(data))
            self.assertNotIn(b"private-test", data)
            self.assertTrue(info["ok"])
            if fmt == "webm":
                self.assertLessEqual(len(data), 256*1024)
                self.assertTrue(info["trimmed"])
                self.assertEqual(info["seconds"], 3)
                decoded = subprocess.run([FF, "-hide_banner", "-c:v", "libvpx-vp9", "-i", "-",
                    "-frames:v", "1", "-pix_fmt", "rgba", "-f", "rawvideo", "-"],
                    input=data, capture_output=True, check=True, timeout=20)
                self.assertNotIn(b"Audio:", decoded.stderr)
                self.assertIn(b"512x512", decoded.stderr)
                self.assertIn(b"20 fps", decoded.stderr)
                alpha = Image.frombytes("RGBA", (size, size), decoded.stdout).getchannel("A")
            else:
                with Image.open(io.BytesIO(data)) as im:
                    self.assertEqual(im.size, (size, size))
                    self.assertGreater(im.n_frames, 1)
                    self.assertEqual(im.info["loop"], 0)
                    alpha = im.convert("RGBA").getchannel("A")
                    boxes = []
                    for i in range(im.n_frames):
                        im.seek(i)
                        boxes.append(im.convert("RGBA").getchannel("A").getbbox())
                    left = min(b[0] for b in boxes)
                    right = max(b[2] for b in boxes)
                    self.assertAlmostEqual(left + right, size, delta=6)
                    self.assertGreater(right-left, size*.85)
                if fmt == "gif":
                    self.assertLessEqual(len(data), 1024**2)
            self.assertEqual(alpha.getextrema(), (0, 255))
            print(fmt, info, "alpha", alpha.getextrema())
        response = export("demo", Export(poses=["wave", "idle"], size=300, white=True, tight=False))
        with zipfile.ZipFile(io.BytesIO(response.body)) as archive:
            self.assertEqual(archive.namelist(), ["wave.gif", "idle.gif"])
            with Image.open(io.BytesIO(archive.read("idle.gif"))) as im:
                self.assertEqual(im.size, (300, 300))
                self.assertEqual(im.convert("RGBA").getpixel((0, 0)), (255,)*4)
                self.assertEqual(im.convert("RGB").getpixel((150, 150)), (255,)*3)
        self.assertEqual(before, self.snapshot())

    @unittest.skipUnless(FF, "未找到 FFmpeg")
    def test_retry_and_cleanup(self):
        with self.assertRaises(HTTPException):
            export("demo", Export(poses=["wave"]))
        self.generate()
        before = self.snapshot()
        with patch.dict(sticker_codec.LIMITS, gif=1):
            response = export("demo", Export(poses=["wave"]))
            info, = json.loads(response.headers["X-Sticker-Report"])
            self.assertFalse(info["ok"])
            self.assertLess(info["fps"], 20)
        with patch.dict(sticker_codec.LIMITS, webm=1), patch.object(sticker_codec, "run", wraps=sticker_codec.run) as run:
            response = export("demo", Export(poses=["wave"], format="webm"))
            self.assertEqual(run.call_count, 5)
            self.assertFalse(json.loads(response.headers["X-Sticker-Report"])[0]["ok"])
        self.assertEqual(before, self.snapshot())
