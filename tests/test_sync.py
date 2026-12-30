import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import app
from backend import routes_media as media, routes_workspace as workspace
from backend import manifest, outputs, safe_files, storage, watcher
from backend.models import CreatePoseRequest, GlobalPatch, PublishRequest, UpdatePoseRequest, WorkbenchConfig


class SyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for change in (patch.object(storage, "DATA_DIR", self.root),
                       patch.object(storage, "CONFIG_FILE", self.root / "config.json"),
                       patch.dict(os.environ, MOCHIDESK_DIR=str(self.root))):
            change.start()
            self.addCleanup(change.stop)
        self.store = storage.StorageManager()
        self.store.initialize()
        self.store.save_config(WorkbenchConfig(watch_dir=str(self.root), workspace_dir=str(self.root / "ws")))
        self.path = manifest.path_for(self.root, "test")
        self.skin = self.store.create_skin("test", "测试")
        self.doc = manifest.initial(self.skin)
        self.doc.update(defaultPose="old", theme={"custom": 42}, persona={"voice": "保留"},
                        fallbacks={"sleep": "old"}, extra=True,
                        poses={"old": {"kind": "static", "image": "old.png", "label": "旧动作",
                                       "category": "core", "tags": ["custom"], "extension": 3}})
        safe_files.write_json(self.path, self.doc)
        asyncio.run(workspace.create_pose("test", CreatePoseRequest(
            pose_id="jump", title="🐳 跳跃", category="L2 角色招牌", anchor="left_edge", menuVisible=False,
            tags=["fun"], slots=["thinking"])))
        self.folder = self.store.get_pose_dirs("test", "jump")["processed"]
        self.webm = self.folder / "jump.webm"
        self.mask = self.folder / "jump_hitmask.png"
        self.webm.write_bytes(b"new video")
        self.mask.write_bytes(b"new mask")
        self.dst = self.path.parent / "anims" / self.webm.name

    def publish(self):
        return asyncio.run(media.publish_pose("test", "jump", PublishRequest()))

    @unittest.skipUnless(shutil.which("ffmpeg"), "requires FFmpeg")
    def test_sparse_and_exact_preview(self):
        from PIL import Image
        from fastapi import FastAPI
        from backend import processor

        source = self.store.get_pose_dirs("test", "jump")["step2_videos"] / "raw.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "color=magenta:s=160x128:r=10:d=2,drawbox=x=30:y=20:w=60:h=80:c=white:t=fill,"
                        "drawbox=x=30:y=20:w=60:h=80:c=red:t=fill:enable='between(t,0.99,1.01)'",
                        "-c:v", "mpeg4", str(source)], check=True)
        manifest.edit(self.store, "test", {"selected_video": source.name}, "jump")
        self.webm.unlink()
        self.mask.unlink()
        self.folder.rmdir()
        router = FastAPI()
        router.include_router(media.router)
        body = json.dumps({"video_filename": source.name, "layout_mode": "anchor",
                           "params": {"canvas_size": 128, "bottom_offset_px": 12, "fps": 10,
                                      "sample_mode": "dynamic", "trim_start": .2, "trim_end": .4}}).encode()

        async def request(query):
            events = []

            async def receive():
                return {"type": "http.request", "body": body}

            async def send(event):
                events.append(event)

            await router({"type": "http", "method": "POST", "path": "/api/skins/test/poses/jump/preview-frame",
                          "headers": [(b"content-type", b"application/json")], "query_string": query},
                         receive, send)
            self.assertEqual(events[0]["status"], 200, events[-1]["body"][:200])
            headers = dict(events[0]["headers"])
            self.assertEqual(headers[b"cache-control"], b"no-store")
            self.assertEqual(headers[b"content-type"], b"image/png")
            with Image.open(BytesIO(events[-1]["body"])) as png:
                self.assertEqual((png.format, png.mode, png.size), ("PNG", "RGBA", (128, 128)))
                self.assertEqual(png.getchannel("A").getextrema(), (0, 255))
                red, green, _, alpha = png.getpixel((40, 60))
                self.assertTrue(red > 180 and green < 60 and alpha > 200)
            self.assertFalse(self.folder.exists())
            return json.loads(headers[b"x-layout"])

        with patch.object(media.queue, "submit_current", side_effect=AssertionError("queued")), \
                patch.object(processor, "_encode", side_effect=AssertionError("full encode")), \
                patch.object(processor, "stabilize_temporal_alpha", side_effect=AssertionError("filter")), \
                patch.object(subprocess, "run", wraps=subprocess.run) as run:
            fast = asyncio.run(request(b"t=1&fast=true"))
            commands = [call.args[0] for call in run.call_args_list if "-ss" in call.args[0]]
            self.assertEqual(len(commands), 5)
            self.assertAlmostEqual(float(commands[-1][commands[-1].index("-ss")+1]), 1.5)
            for cmd in commands:
                self.assertLess(cmd.index("-ss"), cmd.index("-i"))
                self.assertTrue(.2 <= float(cmd[cmd.index("-ss")+1]) < 1.6)
                self.assertEqual(cmd[cmd.index("-frames:v")+1], "1")
                self.assertIn("min(720,ih)", cmd[cmd.index("-vf")+1])
                self.assertFalse(Path(cmd[-1]).exists())
        self.assertEqual(fast["canvas"], [128, 128])
        self.assertEqual(fast["effective_anchor"], "left_edge")
        self.assertEqual(fast["layout_mode"], "anchor")
        self.assertGreater(fast["fill_ratio"], 0)
        self.assertEqual(fast["layout"]["foot_y"], 116)
        self.assertEqual(fast["layout"]["paste_x"], 0)
        exact = asyncio.run(request(b"t=1&fast=false"))
        self.assertEqual(exact.keys(), fast["layout"].keys())
        for field in ("foot_y", "paste_x", "clipped_px"):
            self.assertEqual(exact[field], fast["layout"][field])

    def test_round_trip(self):
        self.publish()
        doc = manifest.load(self.path)
        entry = doc["poses"]["jump"]
        self.assertEqual([entry[k] for k in ("label","category","anchor","menuVisible","tags")],
                         ["🐳 跳跃","signature","left_edge",False,["fun","L2","signature"]])
        self.assertEqual(doc["fallbacks"]["thinking"], "jump")
        workspace.update_globals("test", GlobalPatch(name="鲸鱼", defaultPose="jump", systemPrompt="你好",
                           cursor="water_bubble", accentColor="#123abc", particlePreset="bubbles", badgeIcon="whale_water"))
        workspace.update_pose("test", "jump", UpdatePoseRequest(title="🎈 轻跳", category="L3 隐藏彩蛋",
                        anchor="bottom_edge", menuVisible=True, slots={"thinking":False,"touch_angry":True}))
        self.publish()
        doc = manifest.load(self.path)
        entry = doc["poses"]["jump"]
        self.assertEqual([entry[k] for k in ("label","category","anchor","menuVisible","tags")],
                         ["🎈 轻跳","easter_egg","bottom_edge",True,["fun","L3","easter_egg"]])
        self.assertEqual(doc["persona"], {"voice":"保留","systemPrompt":"你好"})
        self.assertEqual(doc["theme"]["custom"],42)
        self.assertEqual(doc["theme"]["accentColor"],"#123abc")
        self.assertEqual(doc["fallbacks"], {"sleep":"old","touch_angry":"jump"})
        self.assertEqual(doc["poses"]["old"], self.doc["poses"]["old"])
        self.assertTrue(doc["extra"])
        doc["poses"]["jump"]["label"] = "外部新标题"
        safe_files.write_json(self.path, doc)
        self.assertEqual(self.store.get_skin("test").poses[-1].title, "外部新标题")

    def test_migrate_only_missing(self):
        skin = self.store.get_skin("deepseek_whale")
        doc = {"poses":{k:{"tags":[]} for k in manifest.KNOWN}}
        self.assertTrue(manifest.merge(skin, doc, True))
        for k,(label,cat) in manifest.KNOWN.items():
            self.assertEqual(doc["poses"][k], dict(label=label,category=cat,tags=manifest.tags_for(cat,[])))
        self.assertFalse(manifest.merge(skin,doc,True))

    def test_retry_locked_publish(self):
        self.publish()
        self.webm.write_bytes(b"replacement")
        orig = os.replace
        def replace(src,dst):
            if dst == self.dst:
                raise PermissionError("sharing violation")
            orig(src,dst)
        before = self.path.read_bytes()
        with patch("os.replace",replace), patch("backend.safe_files.time.sleep") as delay:
            with self.assertRaises(safe_files.TargetBusy) as err:
                self.publish()
            self.assertEqual(err.exception.path,self.dst)
            self.assertEqual(delay.call_count,5)
        self.assertEqual(self.dst.read_bytes(),b"new video")
        self.assertEqual(self.path.read_bytes(),before)
        self.publish()
        self.assertEqual(self.dst.read_bytes(),b"replacement")

    def test_locked_mask_rolls_back_video(self):
        self.publish()
        self.webm.write_bytes(b"other")
        dst_mask = self.path.parent / "hitmasks" / self.mask.name
        orig = os.replace
        def replace(src,dst):
            if dst == dst_mask:
                raise PermissionError()
            orig(src,dst)
        with patch("os.replace",replace), patch("backend.safe_files.time.sleep"):
            with self.assertRaises(safe_files.TargetBusy):
                self.publish()
        self.assertEqual(self.dst.read_bytes(),b"new video")

    def test_auto_and_manual_share_queue_publish_bypasses_it(self):
        import threading
        from backend.jobs import SerialJobs
        queue = SerialJobs()
        started, release = threading.Event(), threading.Event()
        folder = self.store.get_pose_dirs("test","jump")["step2_videos"]
        (folder / "raw.mp4").write_bytes(b"raw")
        manifest.edit(self.store,"test",{"selected_video":"raw.mp4"},"jump")

        def encoding(*args, **kwargs):
            started.set()
            if not release.wait(5):
                raise RuntimeError("publish blocked")
            return {"webm_size_bytes":1}

        async def exercise():
            pending = asyncio.create_task(media.transcode_pose("test","jump",media.TranscodeRequest()))
            await asyncio.sleep(0)
            jobs = media.jobs()["jobs"]
            self.assertEqual([j["status"] for j in jobs],["running","queued"])
            media.cancel(jobs[1]["id"])
            with self.assertRaises(media.HTTPException) as error:
                await pending
            self.assertEqual(error.exception.status_code,400)
            await media.publish_pose("test","jump",PublishRequest())
            self.assertEqual(self.dst.read_bytes(), self.webm.read_bytes())
            self.assertEqual(queue.snapshot()[0]["status"],"running")

        with patch.object(watcher,"queue",queue), patch.object(media,"queue",queue), \
                patch.object(watcher,"transcode_pose_video",side_effect=encoding), \
                patch.object(media,"transcode_pose_video") as manual:
            try:
                workspace.watcher.trigger_background_transcode("test","jump","raw.mp4")
                self.assertTrue(started.wait(2))
                asyncio.run(exercise())
                manual.assert_not_called()
            finally:
                release.set()
                queue.pool.shutdown()

    def test_busy_build_rolls_back_pair(self):
        build = self.folder / "build.json"
        build.write_bytes(b"old")
        job = self.folder / (".job_" + "e"*32)
        job.mkdir()
        for name in ("jump.webm", "jump_hitmask.png", "jump_preview.png", "build.json"):
            (job / name).write_bytes(b"updated")
        safe_files.write_json(self.folder / ".pending.json", {"job":job.name,"build":True})
        orig = os.replace

        def replace(src,dst):
            if dst == build:
                raise PermissionError()
            orig(src,dst)

        with patch("os.replace",replace), patch("backend.safe_files.time.sleep"):
            with self.assertRaises(safe_files.TargetBusy):
                outputs.install(self.folder,"jump")
        self.assertEqual(self.webm.read_bytes(),b"new video")
        self.assertEqual(self.mask.read_bytes(),b"new mask")
        self.assertEqual(build.read_bytes(),b"old")
        self.assertEqual(outputs.pending_job(self.folder),job)
        outputs.install(self.folder,"jump")
        for path in (self.webm,self.mask,build):
            self.assertEqual(path.read_bytes(),b"updated")

    def test_staged_retry_and_cleanup(self):
        def encoder(exe,source,job,pid,params):
            job.mkdir()
            paths = dict(webm_path=job/self.webm.name,hitmask_path=job/self.mask.name,
                         preview_path=job/"jump_preview.png")
            for p in paths.values():
                p.write_bytes(b"ready")
            return paths
        orig = os.replace
        def replace(src,dst):
            if dst == self.webm:
                raise PermissionError()
            orig(src,dst)
        with patch("os.replace",replace), patch("backend.safe_files.time.sleep"):
            with self.assertRaises(safe_files.TargetBusy):
                outputs.generate(encoder,None,None,self.folder,"jump",None)
        self.assertIsNotNone(outputs.pending_job(self.folder))
        with patch("shutil.rmtree",side_effect=PermissionError()), patch.object(safe_files,"deferred") as q:
            with self.assertLogs("backend.safe_files",level="WARNING"):
                media.retry_install("test","jump")
            q.put.assert_called_once()
        self.assertEqual(self.webm.read_bytes(), b"ready")
        self.assertEqual(self.mask.read_bytes(), b"ready")
        self.assertIsNone(outputs.pending_job(self.folder))

    def test_transient_and_empty(self):
        original = os.replace
        attempts = []
        def replace(src,dst):
            attempts.append(dst)
            if len(attempts)<3:
                raise PermissionError()
            original(src,dst)
        with patch("os.replace",replace), patch("backend.safe_files.time.sleep"):
            safe_files.copy_file(self.webm,self.dst)
        self.assertEqual(len(attempts),3)
        self.mask.write_bytes(b"")
        with self.assertRaises(media.HTTPException):
            self.publish()
        self.assertEqual(manifest.load(self.path),self.doc)

    def test_wait_for_read_write(self):
        with patch("builtins.open",side_effect=PermissionError()):
            self.assertFalse(watcher._wait_file_ready(self.webm,3,0))
        self.assertTrue(watcher._wait_file_ready(self.webm,3,0))

    @unittest.skipUnless(os.name=="nt","Windows sharing modes")
    def test_real_windows_handle(self):
        self.publish()
        with self.dst.open("rb"), patch("backend.safe_files.time.sleep"):
            with self.assertRaises(safe_files.TargetBusy):
                self.publish()
        self.publish()


    def test_locked_download_cleanup(self):
        service = watcher.DownloadWatcherService(self.store, watcher.EventBus())
        self.addCleanup(service.shutdown)
        src = self.root / "POSE_jump.png"
        src.write_bytes(b"download")
        real = Path.unlink
        def unlink(path, *args, **kwargs):
            if path == src:
                raise PermissionError("browser")
            return real(path, *args, **kwargs)
        with patch.object(Path, "unlink", unlink), patch.object(safe_files,"deferred") as q:
            with self.assertLogs("backend.safe_files", level="WARNING"):
                result = service._archive_single_file(src, fingerprint_only=True)
            q.put.assert_called_once()
            queued = q.put.call_args.args[0]
        dest = self.store.get_pose_dirs("test","jump")["step1_images"] / result["filename"]
        self.assertEqual(dest.read_bytes(), b"download")
        src.write_bytes(b"newer download")
        safe_files.cleanup(*queued)
        self.assertEqual(src.read_bytes(), b"newer download")

    def test_first_publish_and_draft(self):
        self.store.create_skin("new", "新角色")
        workspace.update_globals("new", GlobalPatch(systemPrompt="新设定", badgeIcon="cat_paw"))
        asyncio.run(workspace.create_pose("new", CreatePoseRequest(pose_id="hello", title="招手")))
        workspace.update_pose("new", "hello", UpdatePoseRequest(title="👋 你好", slots={"touch_happy": True}))
        target = manifest.path_for(self.root, "new")
        self.assertFalse(target.exists())
        folder = self.store.get_pose_dirs("new", "hello")["processed"]
        (folder / "hello.webm").write_bytes(b"video")
        (folder / "hello_hitmask.png").write_bytes(b"mask")
        asyncio.run(media.publish_pose("new", "hello", PublishRequest()))
        doc = manifest.load(target)
        self.assertEqual(doc["defaultPose"], "hello")
        self.assertEqual(doc["fallbacks"]["touch_happy"], "hello")
        self.assertEqual(doc["theme"]["badgeIcon"], "cat_paw")
        self.assertEqual(doc["persona"]["systemPrompt"], "新设定")
        self.assertEqual(doc["poses"]["hello"]["label"], "👋 你好")
        self.assertEqual(doc["poses"]["hello"]["tags"], ["L1"])

    def test_rebind_does_not_remove_other_targets(self):
        self.publish()
        workspace.update_pose("test","jump",UpdatePoseRequest(slots={"sleep":True}))
        workspace.update_pose("test","old",UpdatePoseRequest(slots={"sleep":False}))
        self.assertEqual(manifest.load(self.path)["fallbacks"]["sleep"],"jump")

    def test_publish_ignores_pending_and_never_waits_or_encodes(self):
        job = self.folder / (".job_" + "f" * 32)
        job.mkdir()
        safe_files.write_json(self.folder / ".pending.json", {"job": job.name})
        with patch.object(media, "transcode_pose_video") as encode, \
             patch.object(outputs, "install") as install, \
             patch.object(watcher, "_wait_file_ready") as wait, \
             patch("backend.safe_files.time.sleep") as delay:
            self.publish()
            for action in (encode, install, wait, delay):
                action.assert_not_called()
        self.assertEqual(outputs.pending_job(self.folder), job)
        self.assertEqual(self.dst.read_bytes(), self.webm.read_bytes())

    def test_publish_while_new_encode_in_progress(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        started, finish = Event(), Event()

        def slow_encode(*args):
            started.set()
            finish.wait(5)
            raise RuntimeError("stop simulated encoder")

        with ThreadPoolExecutor(max_workers=2) as pool:
            encoding = pool.submit(outputs.generate, slow_encode, None, None, self.folder, "jump", None)
            self.assertTrue(started.wait(2))
            try:
                pool.submit(self.publish).result(timeout=1)
                self.assertEqual(self.dst.read_bytes(), self.webm.read_bytes())
            finally:
                finish.set()
            with self.assertRaisesRegex(RuntimeError, "simulated encoder"):
                encoding.result()

    def test_only_new_downloads_poll(self):
        with patch("backend.watcher.time.sleep") as delay:
            self.assertTrue(watcher._wait_file_ready(self.webm))
            self.assertEqual([c.args for c in delay.call_args_list], [(0.12,), (0.12,)])
        service = watcher.DownloadWatcherService(self.store, watcher.EventBus())
        self.addCleanup(service.shutdown)
        src = self.root / "POSE_jump.png"
        src.write_bytes(b"existing")
        with patch.object(watcher, "_wait_file_ready") as wait:
            self.assertEqual(service.scan_history_fingerprints()["archived_count"], 1)
            wait.assert_not_called()

    def test_missing_webm_is_not_encoded(self):
        self.webm.unlink()
        with patch.object(media, "transcode_pose_video") as encoder:
            with self.assertRaises(media.HTTPException) as error:
                self.publish()
            self.assertEqual(error.exception.status_code, 400)
            self.assertIn("请先执行转码", error.exception.detail)
            encoder.assert_not_called()
            self.assertFalse(self.dst.exists())

    def test_versioned_page(self):
        page = asyncio.run(app.index())
        self.assertIn("no-store", page.headers["cache-control"])
        for filename in ("app.js", "workspace.js", "stage.js", "chroma.js", "prompts.js",
                         "publish.js", "manifest.js", "style.css", "manifest.css", "workspace.css", "stage.css"):
            stamp = (app.STATIC_DIR / filename).stat().st_mtime_ns
            self.assertIn(f"/static/{filename}?v={stamp}", page.body.decode())

    def test_manual_encode_has_no_background_completion_toast(self):
        folder = self.store.get_pose_dirs("test", "jump")["step2_videos"]
        (folder / "raw.mp4").write_bytes(b"raw")
        request = media.TranscodeRequest(video_filename="raw.mp4", client="tab-A")
        with patch.object(media, "transcode_pose_video", return_value={}) as encoder, \
             patch.object(app.event_bus, "publish") as emit:
            asyncio.run(media.transcode_pose("test", "jump", request))
            encoder.assert_called_once()
            emit.assert_called_once_with("media_updated", {"skin_id":"test", "pose_id":"jump", "client":"tab-A"})

    def test_zone_publication_repair_and_nonvideo(self):
        self.doc["interaction"] = {"extension": 1, "zones": {"custom": 2}}
        self.doc["poses"]["kit"] = {"kind": "drums", "sprite": "kit.png"}
        safe_files.write_json(self.path, self.doc)
        defaults = {"head": [0, 0, 1, .4], "special": None}
        workspace.update_globals("test", GlobalPatch(zones=defaults))
        zones = {"belly": [.1, .3, .7, .9], "head": None}
        workspace.update_pose("test", "jump", UpdatePoseRequest(zone_draft={"source": "", "zones": zones}))
        result = self.publish()["manifest"]
        self.assertEqual(result["interaction"], {"extension": 1, "zones": {**defaults, "custom": 2}})
        self.assertEqual(result["poses"]["jump"]["zones"], zones)
        self.assertEqual(workspace.get_skin_detail("test")["skin"]["default_zones"], defaults)
        self.webm.unlink()
        self.mask.unlink()
        before = self.dst.stat().st_mtime_ns
        assets = self.store.list_pose_assets("test", "jump")["processed"]
        self.assertTrue(assets["published_only"])
        self.assertEqual(asyncio.run(media.published_media("test","jump","webm")).body, b"new video")
        workspace.update_pose("test", "jump", UpdatePoseRequest(zone_draft={"source": "", "zones": {}}))
        self.assertNotIn("zones", self.publish()["manifest"]["poses"]["jump"])
        self.assertEqual(self.dst.stat().st_mtime_ns, before)
        self.store._skin_file_path("test").unlink()
        result["poses"]["jump"]["zones"] = zones
        safe_files.write_json(self.path, result)
        pose = next(p for p in self.store.get_skin("test").poses if p.pose_id == "jump")
        self.assertEqual(pose.zone_draft["zones"], zones)
        for pid in ("kit", "old"):
            folder = self.store.get_pose_dirs("test", pid)["processed"]
            (folder / (pid+".webm")).write_bytes(b"x")
            (folder / (pid+"_hitmask.png")).write_bytes(b"x")
            with self.assertRaises(media.HTTPException):
                asyncio.run(media.publish_pose("test", pid, PublishRequest()))
            self.assertEqual(manifest.load(self.path)["poses"][pid], self.doc["poses"][pid])
            self.assertFalse((self.dst.parent / (pid+".webm")).exists())

    def test_batch_confirm_only_installed_pairs(self):
        import subprocess
        from PIL import Image
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "color=red:s=128x128:d=0.2", "-c:v", "libvpx-vp9", str(self.webm)], check=True)
        Image.new("RGBA", (64,64), "white").save(self.mask)
        pending = self.folder / (".job_" + "b"*32)
        pending.mkdir()
        safe_files.write_json(self.folder / ".pending.json", {"job": pending.name})
        safe_files.write_json(self.folder / "build.json", {"params":{"fps":30}})
        with patch.object(outputs, "install") as install, patch.object(media, "transcode_pose_video") as encode:
            preview = media.batch_publish("test")
            self.assertIn("待重编", preview["warnings"]["jump"])
            workspace.update_pose("test","jump",UpdatePoseRequest(zone_draft={"source":"","zones":{"tail":None}}))
            preview = media.batch_publish("test")
            self.assertTrue(preview["needs_confirmation"])
            self.assertIn("热区", preview["warnings"]["jump"])
            self.assertFalse(self.dst.exists())
            result = media.batch_publish("test", True)
            self.assertEqual(result["published"], ["jump"])
            self.assertEqual(result["skipped"]["old"], "非视频姿态")
            self.assertEqual(self.dst.read_bytes(), self.webm.read_bytes())
            self.assertEqual(outputs.pending_job(self.folder), pending)
            self.mask.write_bytes(b"broken")
            self.assertIn("jump", media.batch_publish("test", True)["skipped"])
            install.assert_not_called()
            encode.assert_not_called()

    def test_live_revision_follows_changed_root(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        async def run():
            response = await app.sse_events(SimpleNamespace(is_disconnected=AsyncMock(return_value=False)), "test")
            events = response.body_iterator
            try:
                await anext(events)
                self.assertIn("manifest_revision", await anext(events))
                with patch.dict(os.environ, MOCHIDESK_DIR=str(self.root / "other")):
                    self.assertIn("keepalive", await anext(events))
                    switched = json.loads((await anext(events))[6:])
                    self.assertTrue(switched["switched"])
                    self.assertEqual(switched["revision"], "")
            finally:
                await events.aclose()

        asyncio.run(run())

    def test_queued_encodes_recheck_settings(self):
        import threading
        from backend.jobs import SerialJobs
        q = SerialJobs()
        gate = threading.Event()
        self.addCleanup(q.pool.shutdown)
        self.addCleanup(gate.set)
        q.submit("other","p","raw","manual",lambda _:gate.wait(5))
        folder = self.store.get_pose_dirs("test","jump")["step2_videos"]
        (folder / "raw.mp4").write_bytes(b"raw")
        manifest.edit(self.store,"test",{"selected_video":"raw.mp4"},"jump")

        async def run():
            workspace.watcher.trigger_background_transcode("test","jump","raw.mp4")
            pending = asyncio.create_task(media.transcode_pose("test","jump",media.TranscodeRequest()))
            await asyncio.sleep(0)
            self.assertEqual(len(q.snapshot()),3)
            manifest.edit(self.store,"test",{"layout_mode":"legacy"},"jump")
            gate.set()
            with self.assertRaisesRegex(media.HTTPException,"参数已变化"):
                await pending
            self.assertEqual([j["status"] for j in q.snapshot()[1:]],["failed","failed"])

        with patch.object(media,"queue",q), patch.object(watcher,"queue",q), \
                patch.object(media,"transcode_pose_video") as manual, \
                patch.object(watcher,"transcode_pose_video") as auto:
            asyncio.run(run())
            manual.assert_not_called()
            auto.assert_not_called()

    def test_untagged_download_preserved(self):
        service = watcher.DownloadWatcherService(self.store, watcher.EventBus())
        self.addCleanup(service.shutdown)
        self.store.patch_config({"active_slot":{"skin_id":"test","pose_id":"jump"}})
        src = self.root / "holiday.jpg"
        src.write_bytes(b"holiday")
        self.assertIsNone(service._archive_single_file(src))
        self.store.patch_config({"archive_policy":"legacy"})
        with patch.object(watcher,"_wait_file_ready", return_value=True):
            self.assertIsNotNone(service._archive_single_file(src))
        self.assertEqual(src.read_bytes(), b"holiday")
