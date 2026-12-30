import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
from backend import library, manifest, storage
from backend.models import WorkbenchConfig
from backend.safe_files import write_json


async def request(method, path, body=b"", content_type="application/json"):
    """Run the ASGI route including multipart parsing, without starting the watcher."""
    messages = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        messages.append(message)

    await app.app({"type": "http", "method": method, "path": path, "query_string": b"",
                   "headers": [(b"content-type", content_type.encode())]}, receive, send)
    return messages[0]["status"], json.loads(messages[1]["body"])


class LibraryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.ws, self.mochi = root / "ws", root / "MochiDesk"
        data = root / "data"
        for change in (patch.object(storage, "DATA_DIR", data),
                       patch.object(storage, "CONFIG_FILE", data / "config.json"),
                       patch.dict(os.environ, MOCHIDESK_DIR=str(self.mochi))):
            change.start()
            self.addCleanup(change.stop)
        self.store = library.storage
        self.store.save_config(WorkbenchConfig(watch_dir=str(root / "downloads"),
                               workspace_dir=str(self.ws), mochidesk_dir=str(self.mochi),
                               active_slot={"skin_id": "demo", "pose_id": "idle"}))
        self.skin = self.store.create_skin("demo", "测试", package="minimal")
        self.pid = self.skin.poses[0].pose_id
        self.dirs = self.store.get_pose_dirs("demo", self.pid)
        self.target = manifest.path_for(self.mochi, "demo")
        write_json(self.target, {"id": "demo", "defaultPose": self.pid, "poses": {self.pid: {}}})
        self.sibling = self.ws / "other" / "keep.txt"
        self.sibling.parent.mkdir()
        self.sibling.write_bytes(b"keep")

    def delete(self, **kwargs):
        body = json.dumps({"confirm_id": "demo", **kwargs}).encode()
        return asyncio.run(request("DELETE", "/api/skins/demo", body))[0]

    def test_delete_retains_published_and_stops_watching(self):
        self.assertEqual(self.delete(confirm_id="wrong"), 400)
        self.assertTrue(self.store.get_skin("demo"))
        self.assertEqual(self.delete(), 200)
        self.assertFalse((self.ws / "demo").exists())
        self.assertTrue(self.target.is_file())
        self.assertFalse(self.store.get_config().watcher_enabled)
        self.assertFalse(self.store.get_config().active_slot.skin_id)
        self.store.initialize()
        self.assertEqual(self.store.list_skins(), [])
        self.assertEqual(self.sibling.read_bytes(), b"keep")

    def test_delete_published_only(self):
        other = manifest.path_for(self.mochi, "other")
        write_json(other, {"id": "other"})
        self.assertEqual(self.delete(delete_workspace=False, delete_published=True), 200)
        self.assertFalse(self.target.parent.exists())
        self.assertTrue(self.dirs["root"].exists())
        self.assertTrue(other.exists())

    def test_delete_busy_and_unsafe(self):
        for status in ("queued", "running"):
            with patch.object(library.queue, "snapshot", return_value=[dict(skin_id="demo", status=status)]):
                self.assertEqual(self.delete(), 409)
        for sid in ("..", "bad.name", "a\\b"):
            self.assertEqual(asyncio.run(request("DELETE", "/api/skins/"+sid,
                             json.dumps({"confirm_id": sid}).encode()))[0], 400)
        self.store.patch_config({"workspace_dir": str(self.mochi / "skins")})
        self.assertEqual(self.delete(), 400)
        self.assertTrue(self.target.exists())
        self.assertTrue(self.store.get_config().watcher_enabled)

    def upload(self, kind, name, payload=b"sample"):
        body = (f'--fh\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
                'Content-Type: application/octet-stream\r\n\r\n').encode()+payload+b"\r\n--fh--\r\n"
        return asyncio.run(request("POST", f"/api/skins/demo/poses/{self.pid}/upload/{kind}",
                                   body, "multipart/form-data; boundary=fh"))

    def test_upload_numbering_stats_and_confirmations(self):
        with self.store.editing_skin("demo") as skin:
            pose = skin.poses[0]
            pose.image_confirmed = pose.video_confirmed = True
            pose.selected_image, pose.selected_video = "old.jpg", "old.mov"
        with patch.object(library.event_bus, "publish") as notify:
            for kind, name, sub, suffix in [
                ("image", "a.PNG", "step1_images", "_img_01.png"),
                ("image", "b.jpg", "step1_images", "_img_02.jpg"),
                ("video", "v.mp4", "step2_videos", "_raw_01.mp4"),
            ]:
                status, response = self.upload(kind, name)
                self.assertEqual(status, 200, response)
                self.assertEqual(response["filename"], self.pid+suffix)
                self.assertEqual((self.dirs[sub] / response["filename"]).read_bytes(), b"sample")
            self.assertEqual(notify.call_count, 3)
        pose = self.store.get_skin("demo").poses[0]
        self.assertEqual(pose.selected_video, self.pid+"_raw_01.mp4")
        self.assertFalse(pose.video_confirmed)
        self.assertTrue(pose.image_confirmed)
        self.assertEqual(pose.selected_image, "old.jpg")
        card = asyncio.run(request("GET", "/api/skins"))[1]["skins"][0]
        self.assertEqual((card["action_count"], card["published_count"], card["workspace_bytes"]), (6, 1, 18))

    def test_invalid_upload(self):
        for kind, name in [("video", "a.png"), ("image", "a.exe"), ("image", "../x.png")]:
            self.assertEqual(self.upload(kind, name)[0], 400)
        self.assertEqual(self.upload("other", "a.png")[0], 422)
        self.assertEqual(self.upload("image", "a.png", b"")[0], 400)
        self.pid = "missing"
        self.assertEqual(self.upload("image", "a.png")[0], 404)
        self.assertEqual(list(self.dirs["step1_images"].iterdir()), [])

    def test_restore_and_unknown_size(self):
        from io import BytesIO
        from fastapi import UploadFile
        file = UploadFile(BytesIO(b"streamed"), filename="test.mp4")
        self.assertIsNone(file.size)
        result = library.upload("demo", self.pid, "video", file)
        self.assertEqual(result["filename"], self.store.get_skin("demo").poses[0].selected_video)
        self.assertEqual(self.delete(), 200)
        self.assertEqual(library.removed(), ["demo"])
        library.restore("demo")
        self.assertEqual(library.removed(), [])
        self.assertEqual(self.store.get_skin("demo").poses[0].pose_id, self.pid)

    def test_path_boundaries(self):
        from fastapi import HTTPException
        from backend import routes_media as media
        with self.store.editing_skin("demo") as skin:
            skin.reference_ghost_path = str(self.sibling)
        with self.assertRaises(HTTPException):
            asyncio.run(media.get_ghost_image("demo"))
        with patch.object(media.subprocess, "Popen") as start, self.assertRaises(HTTPException):
            asyncio.run(media.reveal_in_explorer({"path":str(self.store._skin_file_path("demo"))}))
        start.assert_not_called()
        with patch.object(library,"redirected",return_value=True), self.assertRaises(HTTPException):
            library.child(self.ws, "demo")
        self.assertEqual(library.child(self.ws, "demo"), self.ws.resolve() / "demo")
        if os.name == "nt":
            self.assertTrue(library.child(self.ws, "DEMO").samefile(self.ws / "demo"))

    def test_installed_detection(self):
        from backend import routes_workspace as workspace
        root = self.ws.parent / "com.mochidesk.app"
        (root / "skins").mkdir(parents=True)
        with patch.dict(os.environ, APPDATA=str(root.parent), MOCHIDESK_DIR=""), patch.object(
                workspace.watcher, "sync_with_config"), patch.object(workspace, "check_ffmpeg"):
            self.assertEqual(workspace.installed_root(), str(root))
            result = workspace._apply_settings({"mochidesk_dir":str(root / "skins")})
            self.assertEqual(result["config"]["mochidesk_dir"], str(root.resolve()))
