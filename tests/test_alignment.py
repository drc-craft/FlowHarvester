import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from fastapi import HTTPException

from backend import alignment as wall, storage
from backend.jobs import SerialJobs
from backend.safe_files import write_json


class AlignmentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.task = self.root / "tasks_demo.json"
        cfg = self.root / "config.json"
        for ctx in (patch.object(storage, "DATA_DIR", self.root),
                    patch.object(storage, "CONFIG_FILE", cfg),
                    patch.dict(os.environ, MOCHIDESK_DIR=str(self.root / "desk"))):
            ctx.start()
            self.addCleanup(ctx.stop)
        write_json(cfg, {"workspace_dir": str(self.root / "ws"), "watch_dir": str(self.root / "downloads")})
        write_json(self.task, {"skin_id": "demo", "name": "test", "extra": 5,
            "alignment": {"groups": {"stand": {"future": 3}}},
            "poses": [{"pose_id": "a", "title": "A", "selected_video": "raw.mp4",
                       "chroma_override": {"future": {"foo": 1}}, "selected_image": "gone.png"},
                      {"pose_id": "b", "title": "B", "selected_video": "gone.mp4",
                       "anchor": "bottom_edge", "step1_prompt": "abc", "step2_prompt": " abc "}]})
        self.dirs = wall.storage.get_pose_dirs("demo", "a")
        self.source = self.dirs["step2_videos"] / "raw.mp4"
        self.source.write_bytes(b"source")

    def test_groups_local_and_validated(self):
        guide = dict(top=.1, chin=.35, foot=.9, reference="a")
        req = wall.Wall(members={"a": "stand", "b": "bottom"},
                        groups={"stand": guide, "bottom": dict(guide, reference="b", foot=1)})
        wall.save_wall("demo", req)
        saved = self.task.read_bytes()
        doc = json.loads(saved)
        self.assertEqual(doc["extra"], 5)
        self.assertEqual(doc["alignment"]["groups"]["stand"], dict(guide, future=3))
        self.assertFalse((self.root / "desk").exists())
        req.groups["stand"].reference = "b"
        with self.assertRaises(HTTPException):
            wall.save_wall("demo", req)
        self.assertEqual(saved, self.task.read_bytes())
        with self.assertRaises(ValueError):
            wall.Guide(**dict(guide, top=-1))

    def build(self):
        meta = dict(filename="raw.mp4", size=6, mtime_ns=str(self.source.stat().st_mtime_ns),
                    sha256=hashlib.sha256(b"source").hexdigest())
        write_json(self.dirs["processed"] / "build.json", dict(source=meta, layout_mode="legacy",
                   params=wall.ChromaParams().model_dump(), anchor="center", pipeline_version=3))

    def test_inspection_hashes_and_no_writes(self):
        self.build()
        ns = self.source.stat().st_mtime_ns
        self.source.write_bytes(b"edited")
        os.utime(self.source, ns=(ns, ns))
        for pid in "ab":
            folder = wall.storage.get_pose_dirs("demo", pid)["processed"]
            for suffix in (".webm", "_hitmask.png", "_preview.png"):
                (folder / (pid + suffix)).write_bytes(b"same")

        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                    for p in self.root.rglob("*")}

        before = snapshot()
        result = wall.inspect_skin("demo")
        self.assertEqual(snapshot(), before)
        self.assertEqual(len(result["产物内容重复"]), 6)
        self.assertEqual(len(result["选片失效"]), 2)
        for key in ("源视频变化", "旧贴边布局", "缺少构建记录", "提示词为空", "两步提示词雷同"):
            self.assertTrue(result[key], key)

    def test_rebuild_skip_unchanged_cancel_and_retry(self):
        req = wall.Rebuild(video_filename="raw.mp4", layout_mode="legacy", params={})
        q = SerialJobs()
        gate = Event()
        self.addCleanup(q.pool.shutdown)
        self.addCleanup(gate.set)
        with patch.object(wall, "queue", q), patch.object(wall, "transcode_pose_video") as encode, \
                patch.object(wall.event_bus, "publish") as notify:
            before = self.task.read_bytes()
            self.assertIsNone(wall.rebuild("demo", "a", req)["id"])
            self.build()
            self.assertIsNone(wall.rebuild("demo", "a", req)["id"])
            self.assertEqual(before, self.task.read_bytes())
            q.submit("demo", "b", "other", "manual", lambda progress: gate.wait(10))
            req.params.scale_factor = 1.2
            job = wall.rebuild("demo", "a", req)["id"]
            with self.assertRaises(HTTPException):
                wall.rebuild("demo", "a", req)
            self.assertTrue(q.cancel(job))
            encode.assert_not_called()
            retry = q.retry(job)
            gate.set()
            q.pool.shutdown()
            self.assertEqual(q.snapshot()[-1]["id"], retry)
            self.assertEqual(q.snapshot()[-1]["status"], "done")
            notify.assert_called_once_with("media_updated", {"skin_id":"demo","pose_id":"a"})
            encode.assert_called_once()
            self.assertEqual(encode.call_args.args[4].future, {"foo": 1})
            self.assertFalse((self.root / "desk").exists())
