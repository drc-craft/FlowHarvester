import asyncio
import json
import os
import tempfile
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

import app
from backend import routes_media as media, routes_workspace as workspace
from backend import manifest, safe_files, storage
from backend.models import ChromaParams


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = self.root / "config.json"
        self.task = self.root / "tasks_demo.json"
        self.target = manifest.path_for(self.root, "demo")
        for change in (patch.object(storage, "DATA_DIR", self.root),
                       patch.object(storage, "CONFIG_FILE", self.cfg),
                       patch.dict(os.environ, MOCHIDESK_DIR=str(self.root))):
            change.start()
            self.addCleanup(change.stop)
        self.store = storage.StorageManager()

    def legacy(self):
        chroma = {"fps": 30, "key_color": "#123456", "future": {"v": 2}}
        safe_files.write_json(self.cfg, {
            "watch_dir": ".", "workspace_dir": str(self.root / "ws"), "custom": 1,
            "mochidesk_dir": "StarCatPet", "default_chroma": chroma})
        safe_files.write_json(self.task, {"skin_id": "demo", "name": "角色", "extra": 2,
            "poses": [{"pose_id": "old", "title": "旧动作", "chroma_override": chroma}]})
        safe_files.write_json(self.target, {"id": "demo", "poses": {"old": {"custom": 3}}})

    def test_local_zone_drafts(self):
        from backend.models import UpdatePoseRequest
        self.legacy()
        original = self.target.read_bytes()
        zones = {"head": [0, .1, 1, .4], "special": None}
        with patch.object(workspace, "storage", self.store):
            workspace.update_pose("demo", "old", UpdatePoseRequest(
                zone_draft={"source": "raw.mp4", "zones": zones}))
        saved = self.store.get_skin("demo").poses[0].zone_draft
        self.assertEqual(saved, {"source": "raw.mp4", "zones": zones})
        self.assertEqual(original, self.target.read_bytes())
        for bad in ([0, 0, 1.1, 1], [0, .3, 1, .3], [.8, .1, .6, .5], [0, 1]):
            with self.assertRaises(ValueError):
                UpdatePoseRequest(zone_draft={"source": "", "zones": {"head": bad}})

    @unittest.skipUnless(shutil.which("ffmpeg"), "requires FFmpeg")
    def test_stage_preview_isolated(self):
        import io
        import subprocess
        from PIL import Image
        from backend.models import TranscodeRequest
        self.legacy()
        folder = self.store.get_pose_dirs("demo", "old")
        source = folder["step2_videos"] / "chosen.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "color=green:s=128x128:r=12:d=1,drawbox=x=30:y=20:w=60:h=80:c=white:t=fill",
                        "-c:v", "mpeg4", str(source)], check=True)
        with self.store.editing_skin("demo") as skin:
            skin.poses[0].selected_video = source.name
        before = self.task.read_bytes()
        req = TranscodeRequest(video_filename=source.name, layout_mode="anchor",
                               params=ChromaParams(fps=12, canvas_size=129, bottom_offset_px=10))
        with patch.object(media, "storage", self.store):
            self.assertAlmostEqual(media.source_fps("demo", "old", source.name)["fps"], 12)
            with self.assertRaises(media.HTTPException):
                media.source_fps("demo", "old", "other.mp4")
            result = asyncio.run(media.stage_frame("demo", "old", req, .5))
        self.assertEqual(json.loads(result.headers["x-layout"])["foot_y"], 118)
        with Image.open(io.BytesIO(result.body)) as frame:
            self.assertEqual(frame.size, (128, 128))
            self.assertEqual(frame.getpixel((64, 64))[3], 255)
        self.assertFalse(list(folder["processed"].iterdir()))
        self.assertEqual(before, self.task.read_bytes())

    def test_batch_prompt_atomic(self):
        self.legacy()
        with patch.object(workspace, "storage", self.store):
            workspace.batch_prompts("demo", {"old": {"step1_prompt": "手写"}})
            with self.assertRaises(workspace.HTTPException):
                workspace.batch_prompts("demo", {"old": {"motion": "微动", "step1_prompt": "覆盖"}})
            pose = self.store.get_skin("demo").poses[0]
            self.assertEqual((pose.motion, pose.step1_prompt), ("", "手写"))

    def test_packages_locks_and_routing(self):
        self.legacy()
        from backend.prompts import supplement
        from backend.watcher import DownloadWatcherService, EventBus
        other = self.store.create_skin("other_skin", "other", package="minimal")
        self.assertEqual(len(other.poses), 6)
        self.assertTrue({"touch_happy", "touch_angry"} <= {s for p in other.poses for s in p.slots})
        self.assertEqual(other.genes.backdrop, "#00FF00")
        other.poses[-1].pose_id = "custom_angry"
        supplement(other, "full")
        self.assertEqual(len(other.poses), 15)
        poses = {p.pose_id: p for p in other.poses}
        for pid in ("walk_move", "window_sit", "snack_drink"):
            self.assertEqual(poses[pid].anchor, "center")
            self.assertEqual(poses[pid].slots, {"walk_move": ["walk_step"], "window_sit": ["dock_sit"],
                                               "snack_drink": ["drink_boba", "pose_drink_boba"]}[pid])
        self.assertEqual(next(p for p in other.poses if p.pose_id == "edge_peek").anchor, "left_edge")
        with self.store.editing_skin("demo") as skin:
            supplement(skin, "minimal")
            skin.poses[1].title = "自定义"
            supplement(skin, "full")
            supplement(skin, "full")
            self.assertEqual(len(skin.poses), 16)
            self.assertEqual(skin.poses[1].title, "自定义")
        manifest.edit(self.store, "demo", {"step1_prompt":"手写","step1_locked":True}, "old")
        manifest.edit(self.store, "demo", {"step1_prompt":"手改"}, "old")
        self.assertTrue(self.store.get_skin("demo").poses[0].step1_locked)
        manifest.edit(self.store, "demo", {"step2_prompt":"视频"}, "old")
        service = DownloadWatcherService(self.store, EventBus())
        self.addCleanup(service.shutdown)
        self.assertEqual(service._match_fingerprint("FH_10_other_skin_POSE_IDLE_CALM_1.png", "demo"),
                         ("other_skin", "idle_calm"))
        self.assertEqual(service._match_fingerprint("POSE_idle_calm.jpg", "demo"), ("demo","idle_calm"))
        self.assertIsNone(service._resolve_target("FH_3_bad_POSE_old.jpg", False))

    def test_preflight_new_candidate(self):
        from backend import preflight
        from PIL import Image
        import io
        self.legacy()
        source = self.store.next_asset_path("demo","old","image",".png")
        img = Image.new("RGB",(160,90),"lime")
        img.paste("red",(20,20,120,90))
        img.save(source)
        before = source.read_bytes()
        info = preflight.inspect_image(self.store,"demo","old",source.name)
        self.assertEqual(info["box"], (20,20,120,90))
        with self.assertRaises(ValueError):
            preflight.save_canvas(self.store,"demo","old",io.BytesIO(before))
        buf = io.BytesIO()
        Image.new("RGB",(1920,1080),"lime").save(buf,"PNG")
        name = preflight.save_canvas(self.store,"demo","old",buf)
        self.assertEqual(name,"old_img_02.png")
        self.assertEqual(source.read_bytes(),before)
        self.assertIsNone(self.store.get_skin("demo").poses[0].selected_image)

    def test_reads_are_pure(self):
        self.store.get_config()
        self.assertIsNone(self.store.get_skin("demo"))
        self.assertEqual(list(self.root.iterdir()), [])
        self.legacy()
        before = {p: p.read_bytes() for p in (self.cfg, self.task, self.target)}
        self.store.list_skins()
        detail = workspace.get_skin_detail("demo")["skin"]
        self.assertEqual(detail["poses"][0]["chroma_override"]["fps"], 30)
        self.assertEqual(self.store.get_config().default_chroma.choke, 0.06)
        self.assertFalse((self.root / "ws").exists())
        self.assertEqual(before, {p: p.read_bytes() for p in before})

    def test_media_refresh_only_enumerates_one_pose(self):
        self.legacy()
        with patch.object(app.storage, "list_pose_assets", return_value={}) as assets:
            result = workspace.pose_media("demo", "old")
            assets.assert_called_once_with("demo", "old")
        self.assertEqual(result["chroma_override"]["fps"], 30)
        self.assertNotIn("step1_prompt", result)
        self.assertFalse(result["pending"])

    def test_migration_backed_up_and_idempotent(self):
        self.legacy()
        before = {p: p.read_bytes() for p in (self.cfg, self.task, self.target)}
        self.assertEqual(set(self.store.migrate("demo")), set(before))
        folder, = (self.root / "backups").iterdir()
        for p in before:
            self.assertEqual((folder / p.name).read_bytes(), before[p])
        self.assertEqual(manifest.load(self.target)["poses"]["old"]["label"], "旧动作")
        self.assertEqual(self.store.migrate("demo"), [])
        self.assertEqual(len(list((self.root / "backups").iterdir())), 1)

    def test_patch_preserves_unknowns_and_environment(self):
        self.legacy()
        self.store.patch_config({"default_chroma": {"crf": 28}})
        self.store.patch_config({"mute_sound": True})
        raw = json.loads(self.cfg.read_bytes())
        self.assertEqual(raw["mochidesk_dir"], "StarCatPet")
        self.assertEqual(raw["custom"], 1)
        self.assertEqual(raw["default_chroma"]["crf"], 28)
        self.assertEqual(raw["default_chroma"]["future"], {"v": 2})
        manifest.edit(self.store, "demo", {"chroma_override": ChromaParams(crf=27)}, "old")
        pose = self.store.get_skin("demo").poses[0]
        self.assertEqual(pose.chroma_override.fps, 30)
        self.assertEqual(pose.chroma_override.future, {"v": 2})
        self.assertEqual(pose.chroma_override.crf, 27)

    def test_upload_preserves_interleaved_selection(self):
        self.legacy()
        store = self.store

        class Upload:
            filename = "reference.png"

            async def read(self):
                manifest.edit(store, "demo", {"selected_video": "new.mp4"}, "old")
                return b"image"

        asyncio.run(media.upload_skin_ghost("demo", Upload()))
        skin = self.store.get_skin("demo")
        self.assertEqual(skin.poses[0].selected_video, "new.mp4")
        self.assertTrue(Path(skin.reference_ghost_path).exists())

    def test_manifest_failure_reverts_local_task(self):
        self.legacy()
        before = self.task.read_bytes()
        original = os.replace

        def replace(src, dst):
            if dst == self.target:
                raise PermissionError()
            original(src, dst)

        with patch("os.replace", replace), patch("backend.safe_files.time.sleep"):
            with self.assertRaises(safe_files.TargetBusy):
                manifest.edit(self.store, "demo", {"title": "修改"}, "old")
        self.assertEqual(self.task.read_bytes(), before)
        self.assertNotIn("label", manifest.load(self.target)["poses"]["old"])

    def test_rollback_continues_and_keeps_failed_backup(self):
        a, b, source = (self.root / n for n in ("a", "b", "new"))
        for path in (a, b, source):
            path.write_bytes(path.name.encode())
        original = os.replace

        def replace(src, dst):
            if dst == b and src.suffix == ".bak":
                raise PermissionError()
            original(src, dst)

        with patch("os.replace", replace), patch("backend.safe_files.time.sleep"):
            with self.assertRaisesRegex(RuntimeError, "回滚未完成"):
                with safe_files.commit_files([(source, a), (source, b)]):
                    raise ValueError("commit failed")
        self.assertEqual(a.read_bytes(), b"a")
        backup, = self.root.glob("*.bak")
        self.assertEqual(backup.read_bytes(), b"b")
