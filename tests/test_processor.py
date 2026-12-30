import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image
from pydantic import ValidationError

from backend.models import ChromaParams, SkinTaskFile, WorkbenchConfig
from backend.processor import (
    apply_seamless_loop, chroma_unmix_rgba, find_loop_cuts, normalize_frames_to_square,
    sample_screen_bg, save_union_hitmask, transcode_pose_video,
)


class PipelineTests(unittest.TestCase):
    def test_old_settings(self):
        old = {"choke": 0.09, "loop_mode": "crossfade"}
        config = WorkbenchConfig(watch_dir=".", default_chroma=old)
        skin = SkinTaskFile(skin_id="skin", name="Skin", poses=[
            {"pose_id": "test", "title": "Test", "chroma_override": old}
        ])
        for p in (config.default_chroma, skin.poses[0].chroma_override):
            self.assertEqual(p.choke, 0.09)
            self.assertEqual(p.loop_mode, "crossfade")
            self.assertEqual(p.scale_factor, 1)
            self.assertEqual(p.despill_strength, 0.7)
            self.assertEqual(p.crossfade_duration, 0.25)
            self.assertFalse(p.protect_interior_color)
            self.assertEqual(p.interior_hole_min_area, 800)
        for key, value in (("scale_factor", 2.51), ("despill_strength", -0.1),
                           ("crossfade_duration", 0.07), ("interior_hole_min_area", -1)):
            with self.assertRaises(ValidationError):
                ChromaParams(**{key: value})

    def test_key_and_protection(self):
        for key in [(0, 255, 0), (255, 0, 255), (0, 0, 255), (230, 110, 30), (100, 100, 100)]:
            with self.subTest(key=key):
                rgb = np.full((96, 96, 3), key, np.uint8)
                rgb[:6, :6] = 255
                rgb[8:88, 8:88] = 255
                rgb[15:25, 15:25] = key
                rgb[35:70, 35:70] = key
                rgb[80:, 40:45] = key
                bg = sample_screen_bg(rgb, np.zeros(3))
                np.testing.assert_array_equal(bg, key)
                normal = np.asarray(chroma_unmix_rgba(rgb, bg))
                self.assertEqual(normal[20, 20, 3], 0)
                protected = np.asarray(chroma_unmix_rgba(rgb, bg, protect_interior_color=True))
                self.assertEqual(tuple(protected[20, 20]), (*key, 255))
                self.assertEqual(protected[50, 50, 3], 0)
                self.assertEqual(protected[84, 42, 3], 0)
                self.assertEqual(protected[5, 90, 3], 0)
                self.assertEqual(protected[30, 30, 3], 255)

    def test_despill(self):
        for key, pixel in [((0, 255, 0), (80, 180, 120)), ((0, 0, 255), (80, 120, 180)),
                           ((255, 0, 255), (180, 80, 150))]:
            rgb = np.full((16, 16, 3), pixel, np.uint8)
            a, b = [np.asarray(chroma_unmix_rgba(rgb, key, despill_strength=v))[0, 0]
                    for v in (0, 1)]
            axis = np.array(key) - np.mean(key)
            self.assertEqual(a[3], b[3])
            self.assertGreater(a[:3] @ axis, b[:3] @ axis)

    def test_seam_velocity_and_tail(self):
        # 两个姿态相同的尾帧中，选择运动朝向也相同的一帧。
        values = [10, 20, 41, 61, 82, 103, 151, 140, 120, 100, 80, 20, 10, 0, 10, 10]
        frames = [Image.new("RGBA", (5, 5), (x, 0, 0, 255)) for x in values]
        self.assertEqual(find_loop_cuts(frames), (0, 1))
        self.assertEqual(find_loop_cuts(frames, fade_len=6), (0, 1))
        self.assertEqual(len(apply_seamless_loop(frames, "auto_seamless", 10, 0.1)), 14)

    def test_premultiplied_fade(self):
        frames = [Image.new("RGBA", (3, 3), color) for color in
                  [(255, 0, 0, 255)] * 6 + [(0, 0, 255, 0)] * 6]
        for mode in ("crossfade", "auto_seamless"):
            result = apply_seamless_loop(frames, mode, 10, 0.2)
            self.assertEqual(result[-1].getpixel((1, 1)), (255, 0, 0, 170))
            self.assertEqual(result[-2].getpixel((1, 1)), (255, 0, 0, 85))
        self.assertEqual(len(apply_seamless_loop(frames, "crossfade", 10, 0.3)), 9)
        self.assertEqual(len(apply_seamless_loop(frames[:3], "auto_seamless", 60, 1)), 2)

    def test_temporal_stream_and_disk_sequence(self):
        from backend.processor import stabilize_temporal_alpha
        from backend.frame_store import Frames
        values = [100, 130, 100, 120, 100, 130]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frames = stabilize_temporal_alpha(
                (np.full((8,8,4), (20,40,60,a), np.uint8) for a in values), root=root)
            self.assertIsInstance(frames, Frames)
            self.assertTrue(all(isinstance(path, Path) for path in frames.items))
            self.assertFalse(list(root.glob("*.alpha")))
            self.assertLess(frames[1].getpixel((0,0))[3], 130)
            self.assertEqual(frames[0].getpixel((0,0))[:3], (20,40,60))
            self.assertEqual(len(apply_seamless_loop(frames, "pingpong", 24)),10)
            self.assertEqual(len(apply_seamless_loop(frames, "crossfade", 10, .2)),4)

    def test_scale_and_alpha(self):
        frames = [Image.new("RGBA", (20, 40), (200, 100, 0, 128))]
        result, _, layout = normalize_frames_to_square(
            frames, square_size=200, override_ratio=0.8, foot_baseline_y=170, scale_factor=0.5)
        self.assertEqual(layout["foot_y"], 170)
        self.assertEqual(result[0].getbbox(), (80, 90, 120, 170))
        self.assertEqual(result[0].getpixel((90, 130))[3], 128)

    def test_mask(self):
        frames = []
        for i in range(10):
            rgba = np.zeros((256, 256, 4), np.uint8)
            rgba[2, 2, 3] = 255
            if i < 2:
                rgba[10:20, 10:20, 3] = 32
            if i == 0:
                rgba[30:40, 30:40, 3] = 255
            frames.append(Image.fromarray(rgba))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mask.png"
            for n, transient in [(10, 0), (3, 255)]:
                save_union_hitmask(frames[:n], path)
                with Image.open(path) as im:
                    self.assertEqual(im.size, (256, 256))
                    self.assertEqual(im.getpixel((2, 2))[3], 0)
                    self.assertEqual(im.getpixel((15, 15))[3], 255)
                    self.assertEqual(im.getpixel((35, 35))[3], transient)

    @unittest.skipUnless(shutil.which("ffmpeg"), "requires FFmpeg")
    def test_transcode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.mkv"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "color=magenta:s=128x128:r=10:d=2,drawbox=x=30:y=20:w=60:h=80:c=white:t=fill",
                            "-c:v", "ffv1", str(source)], check=True)
            params = ChromaParams(fps=10, canvas_size=129, bottom_offset_px=12, trim_start=0.2,
                                  trim_end=0.2, scale_factor=0.8, loop_mode="auto_seamless")
            result = transcode_pose_video("ffmpeg", source, root, "test", params)
            build = json.loads((root / "build.json").read_text("utf8"))
            self.assertEqual(build["canvas"],[128,128])
            self.assertEqual(len(build["source"]["sha256"]),64)
            self.assertEqual(build["layout_mode"],"legacy")
            self.assertEqual(build["params"]["sample_mode"],"first_frame")
            self.assertEqual(build["union_bbox"],result["layout"]["union_bbox"])
            self.assertEqual(result["frames_raw"], 16)
            self.assertEqual(result["layout"]["foot_y"], 116)
            self.assertGreater(result["webm_size_bytes"], 0)
            self.assertGreater(result["mask_stats"]["opaque_ratio"], 0.1)
            with Image.open(result["preview_path"]) as im:
                self.assertEqual(im.getpixel((0, 0))[3], 0)
                self.assertEqual(im.getpixel((64, 64))[3], 255)
