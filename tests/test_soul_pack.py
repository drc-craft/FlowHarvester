import asyncio
import io
import json
import os
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from backend import ai_service, manifest, mochipack, publisher, safe_files, soul, storage
from backend.models import PublishRequest, WorkbenchConfig
from backend.routes_soul import storage as store
from tests.test_library import request


def archive(files, prefix=""):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
        if prefix:
            out.writestr(prefix, b"")
        for name, data in files.items():
            out.writestr(prefix + name if isinstance(name, str) else name, data)
    return buf


class StudioTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        data, self.mochi = root / "data", root / "MochiDesk"
        for change in (patch.object(storage, "DATA_DIR", data),
                       patch.object(storage, "CONFIG_FILE", data / "config.json"),
                       patch.object(ai_service, "CREDENTIALS", root / "private.json"),
                       patch.dict(os.environ, MOCHIDESK_DIR=str(self.mochi))):
            change.start()
            self.addCleanup(change.stop)
        store.save_config(WorkbenchConfig(workspace_dir=str(root / "ws"), watch_dir=str(root / "dl"),
                                         mochidesk_dir=str(self.mochi)))
        self.path = manifest.path_for(self.mochi, "demo")
        self.folder = self.path.parent
        self.doc = dict(id="demo", name="团子", defaultPose="idle", extra={"custom": 2},
                        persona={"systemPrompt": "测试", "x": True}, poses={
                            "idle": dict(video="anims/idle.webm", hitmask="hitmasks/a.png"),
                            "sleep": dict(kind="static", image="sprites/sleep.png"),
                            "drum": dict(kind="drums", sheet="anims/sheet.webp", hitmask="hitmasks/b.png")})
        self.files = {n: b"media" for n in mochipack.references(self.doc)}
        self.files.update({"skin.json": soul.encoded(self.doc), "preview.png": b"preview",
                           "dialogues.json": soul.encoded({"custom": {"field": 42}, "touch_head": ["嗯"]})})
        for name, data in self.files.items():
            dst = self.folder / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)

    def call(self, method="GET", payload=None, suffix="", sid="demo", code=200):
        url = "/api/skins/" + sid + "/soul" + suffix
        status, body = asyncio.run(request(method, url, json.dumps(payload).encode()))
        self.assertEqual(status, code, body)
        return body

    def snapshot(self):
        return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.folder.rglob("*") if p.is_file()}

    def test_read_validate_save_and_conflict(self):
        original = self.snapshot()
        body = self.call()
        self.assertEqual(original, self.snapshot())
        self.assertFalse(store._skin_file_path("demo").exists())
        value = body["value"]
        self.assertEqual(len(value["life"]["presets"]), 4)
        value["life"]["active_preset"] = "focus"
        value["voice"].update(ttsVoiceUri="speech:demo", ttsSpeed=1.25)
        value["dialogues"]["touch_head"] = ["你好"]
        p = value["life"]["presets"]["focus"]
        p["angry_hits"] = p["warn_hits"]
        self.call("PUT", body, code=422)
        p["angry_hits"] += 1
        p["idle_wait_seconds"] = 1.0
        self.call("PUT", body, code=422)
        p["idle_wait_seconds"] = 8
        self.assertEqual(original, self.snapshot())
        self.call("PUT", body)
        self.assertEqual(self.call()["value"], value)
        self.assertEqual(soul.read(self.path)["extra"], self.doc["extra"])
        self.assertTrue(soul.read(self.path)["persona"]["x"])
        self.call("PUT", body, code=422)

    def test_invalid_existing_blocks_publication_and_save(self):
        body = self.call()
        (self.folder / "life.json").write_text("{}", "utf8")
        before = self.snapshot()
        self.call("PUT", body, code=422)
        with self.assertRaises(ValueError):
            publisher.publish_existing(store, "demo", "idle", PublishRequest())
        with self.assertRaises(ValueError):
            manifest.edit(store, "demo", {"name": "新名字"})
        with self.assertRaises(ValueError):
            mochipack.export_pack(store, "demo", "")
        self.assertEqual(before, self.snapshot())

    def test_first_publication(self):
        skin = store.create_skin("new", "新角色", package="minimal")
        pid = skin.poses[0].pose_id
        body = self.call(sid="new")
        life = body["value"]["life"]
        life["codex"] = [dict(title="鲸", triggers=["海"], content="深海",
                              suggest=dict(intent="default", pose_id=pid))]
        preset = life["presets"][life["active_preset"]]
        preset.update(persona_prompt="深海"*400, example_dialogues=[
            dict(user=f"问题{i}", assistant="鲸"*90) for i in range(8)])
        self.call("PUT", body, sid="new")
        target = manifest.path_for(self.mochi, "new")
        self.assertFalse(target.parent.exists())
        folder = store.get_pose_dirs("new", pid)["processed"]
        for suffix in (".webm", "_hitmask.png"):
            (folder / (pid + suffix)).write_bytes(b"installed")
        publisher.publish_existing(store, "new", pid, PublishRequest())
        self.assertEqual(self.call(sid="new")["value"], body["value"])
        self.assertFalse(hasattr(store.get_skin("new"), "soul_draft"))

        published = self.call(sid="new")
        life["presets"][life["active_preset"]]["example_dialogues"][0]["user"] = "你好"
        published["value"]["life"] = life
        self.call("PUT", published, sid="new")
        publisher.publish_existing(store, "new", pid, PublishRequest())
        data = mochipack.export_pack(store, "new", "")
        repaired = mochipack.install(store, io.BytesIO(data), "")["skin_id"]
        self.assertEqual(self.call(sid=repaired)["value"]["life"], life)
        manifest.edit(store, repaired, {"title": "返修"}, pid)
        _, files = mochipack.unpack(io.BytesIO(mochipack.export_pack(store, repaired, "")), "")
        self.assertEqual(json.loads(files["life.json"]), life)

    def test_ai_copy_paste_and_key_isolation(self):
        body = self.call()
        before = self.snapshot()
        def ask(code=200):
            return self.call("POST", body, "/suggest", code=code)
        self.assertIn("example_dialogues", ask()["instruction"])
        raw = json.dumps(dict(persona_prompt="试试", example_dialogues=[], dialogues={"life_back": ["回来啦"]}))
        body["pasted"] = raw
        candidate = ask()
        self.assertEqual(candidate["value"]["dialogues"]["custom"], {"field": 42})
        del body["pasted"]
        safe_files.write_json(ai_service.CREDENTIALS, {"key": "private-value"})
        with patch.object(ai_service, "complete", return_value=raw) as complete:
            self.assertEqual(ask(), candidate)
            self.assertNotIn("private-value", complete.call_args.args[1])
        body["pasted"] = raw.replace("life_back", "private-value")
        self.assertNotIn("private-value", str(ask(422)))
        self.assertEqual(before, self.snapshot())

    def test_clean_export_repair_and_reexport(self):
        self.call("PUT", self.call())
        for private in ("build.json", "tasks_demo.json", "workspace/raw.mp4", "sprites/ai.json"):
            f = self.folder / private
            f.parent.mkdir(exist_ok=True)
            f.write_bytes(b"secret")
        before = self.snapshot()
        data = mochipack.export_pack(store, "demo", "")
        self.assertNotIn(b"secret", data)
        with zipfile.ZipFile(io.BytesIO(data)) as pack:
            self.assertEqual(set(pack.namelist()), set(self.files) | {"life.json"})
        result = mochipack.install(store, io.BytesIO(data), "")
        self.assertEqual(result["skin_id"], "demo_2")
        self.assertEqual(before, self.snapshot())
        self.assertEqual(len(store.get_skin("demo_2").poses), 3)
        manifest.edit(store, "demo_2", {"title": "待机返修"}, "idle")
        new = mochipack.export_pack(store, "demo_2", "")
        doc, files = mochipack.unpack(io.BytesIO(new), "")
        self.assertEqual(doc["poses"]["idle"]["label"], "待机返修")
        self.assertEqual(files["anims/idle.webm"], b"media")

    def test_missing_references(self):
        for name in mochipack.references(self.doc):
            path = self.folder / name
            path.unlink()
            with self.assertRaisesRegex(ValueError, name):
                mochipack.export_pack(store, "demo", "")
            with self.assertRaises(ValueError):
                mochipack.unpack(archive({k:v for k,v in self.files.items() if k != name}), "")
            path.write_bytes(self.files[name])

    def test_save_rolls_back_three_files(self):
        body = self.call()
        before = self.snapshot()
        body["value"]["dialogues"]["touch_head"] = ["更新"]
        copy = safe_files.copy_file

        def fail_skin(src, dst):
            if dst == self.path:
                raise PermissionError()
            copy(src, dst)

        with patch.object(safe_files, "copy_file", side_effect=fail_skin):
            self.call("PUT", body, code=400)
        self.assertEqual({p: v[0] for p, v in self.snapshot().items()}, {p: v[0] for p, v in before.items()})

    def test_upload_api_and_download_name(self):
        from backend.routes_soul import download
        response = download("demo")
        self.assertIn('filename="demo.mochipack"', response.headers["content-disposition"])
        body = (b'--testboundary\r\nContent-Disposition: form-data; name="file"; filename="demo.mochipack"\r\n'
                b'Content-Type: application/zip\r\n\r\n' + response.body + b'\r\n--testboundary--\r\n')
        code, data = asyncio.run(request("POST", "/api/mochipack", body, "multipart/form-data; boundary=testboundary"))
        self.assertEqual(code, 200, data)
        self.assertEqual(data["skin_id"], "demo_2")
        self.assertEqual(self.call(sid="demo_2")["value"], self.call()["value"])

    def test_illegal_entries(self):
        link = zipfile.ZipInfo("sprites/link.png")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for name in ("../x.png", "/sprites/x.png", "C:/evil.png", "sprites/../x.png",
                     "sprites/con.png", "sprites/x.png:y.png", "build.json", "tasks_demo.json", link,
                     "workspace/input.webm", "sprites/tool.exe", "Life.json", "sprites/SLEEP.png",
                     "sprites/ai.json", "dialogues.JSON"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                mochipack.install(store, archive({**self.files, name: b"bad"}), "")
        # Windows ZipInfo normalizes separators while writing. Inject the raw wire name.
        raw = archive({**self.files, "anims/evil.webm": b"bad"}).getvalue()
        with self.assertRaises(ValueError):
            mochipack.install(store, io.BytesIO(raw.replace(b"anims/evil", b"anims\\evil")), "")
        self.assertFalse((self.folder.parent / "demo_2").exists())

    def test_underreported_stream_read_limits(self):
        for name, limit in (("life.json", 8), ("anims/idle.webm", 14)):
            stream = archive({"skin.json": b"{}", name: b"x"})
            original = zipfile.ZipFile.open
            reads = []

            class Oversized(io.BytesIO):
                def read(self, size=-1):
                    reads.append(size)
                    return super().read(size)

            def open_entry(pack, entry, *args, **kwargs):
                if entry.filename == name:
                    return Oversized(b"x"*32)
                return original(pack, entry, *args, **kwargs)

            with self.subTest(name=name), patch.object(mochipack, "TOTAL", 16), patch.object(
                    soul, "LIMIT", 8), patch.object(zipfile.ZipFile, "open", open_entry):
                with self.assertRaisesRegex(ValueError, "解压大小超限"):
                    mochipack.unpack(stream, "")
                self.assertEqual(reads, [limit + 1])

    def test_limits_nested_and_rollback(self):
        for field, limit in (("TOTAL", 128), ("COUNT", 3)):
            with patch.object(mochipack, field, limit), self.assertRaises(ValueError):
                mochipack.unpack(archive(self.files), "")
        for prefix in ("wrong/", "x/demo/"):
            with self.assertRaises(ValueError):
                mochipack.unpack(archive(self.files, prefix), "")
        with patch.object(store, "save_skin", side_effect=OSError), self.assertRaises(OSError):
            mochipack.install(store, archive(self.files, "demo/"), "")
        self.assertFalse((self.folder.parent / "demo_2").exists())
        self.assertEqual(mochipack.install(store, archive(self.files, "demo/"), "")["skin_id"], "demo_2")

    def test_sensitive_and_invalid_manifests(self):
        for extra in ({"api_key": "hidden"}, {"file": "E:\\path"}, {"text": "private-value"},
                      {"nested": [{"secret": "bad"}]}, {"path": "/home/private"}):
            safe_files.write_json(self.path, {**self.doc, "extension": extra})
            with self.assertRaises(ValueError):
                mochipack.export_pack(store, "demo", "private-value")
            with self.assertRaises(ValueError):
                mochipack.unpack(archive({**self.files, "skin.json": self.path.read_bytes()}), "private-value")
        for bad in ({"life.json": b"{}"}, {"sprites/x.png": b"private-value"},
                    {"anims/idle.webm": b"file:///local"}, {"sprites/workspace/a.png": b"raw"}):
            with self.assertRaises(ValueError):
                mochipack.unpack(archive({**self.files, **bad}), "private-value")
