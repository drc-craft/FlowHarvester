"""MochiDesk public assets only. Validate a bounded snapshot before installation."""
import io
import re
import stat
import tempfile
import zipfile
import zlib
from pathlib import Path

from . import manifest, safe_files, soul
from .models import SkinTaskFile
from .paths import contained, redirected
from .storage import PUBLISH_LOCK

COUNT, TOTAL = 2048, 256 << 20
DOCS = ("skin.json", "life.json", "dialogues.json")
COMPONENT = re.compile(r'[^\\/:?*"<>|\x00-\x1f\x7f-\x9f]+')
DEVICE = re.compile(r"(?i)con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³]")
ASSET = re.compile(r"(?:anims/[^/]+\.(?:webm|webp)|hitmasks/[^/]+\.png|"
                   r"sprites/(?:[^/]+/)*[^/]+\.(?:png|jpg|jpeg|webp|gif|bmp|ico|cur)|"
                   r"(?:preview|cover|thumbnail)\.(?:png|jpg|jpeg|webp))")
SOURCES = {"video": ("video", ".webm"), "static": ("image", ".png"), "drums": ("sheet", ".webp")}


def components(name):
    for part in name.split("/"):
        if (not COMPONENT.fullmatch(part) or part.endswith((" ", ".")) or part.startswith(".")
                or DEVICE.fullmatch(part.split(".")[0].rstrip()) or "~" in part):
            raise ValueError("不安全的包路径")
    if name.startswith("sprites/") and "workspace" in name.casefold().split("/"):
        raise ValueError("禁止打包工作区")


def identifier(sid):
    if not isinstance(sid, str) or not re.fullmatch("[A-Za-z0-9_-]+", sid):
        raise ValueError("角色或动作 ID 无效")
    components(sid)


def references(doc):
    identifier(doc.get("id"))
    poses = doc.get("poses")
    if (not isinstance(poses, dict) or not poses or not isinstance(doc.get("defaultPose"), str)
            or doc["defaultPose"] not in poses):
        raise ValueError("缺少已发布的默认动作，请先发布")
    name = doc.get("name", "")
    if (not isinstance(name, str) or len(name) > 100 or any(ord(c) < 32 for c in name)
            or not all(isinstance(doc.get(k, {}), dict) for k in ("persona", "theme", "fallbacks"))):
        raise ValueError("角色名或清单结构异常")
    size = doc.get("canvasSize", [600, 600])
    if not isinstance(size, list) or len(size) != 2 or not all(type(n) is int and 0 < n < 2**32 for n in size):
        raise ValueError("画布尺寸异常")
    paths = {}
    for pid, pose in poses.items():
        identifier(pid)
        if (not isinstance(pose, dict) or not isinstance(pose.get("kind", "video"), str)
                or pose.get("kind", "video") not in SOURCES):
            raise ValueError(f"{pid} 动作类型无效")
        kind = pose.get("kind", "video")
        field, ext = SOURCES[kind]
        required = [(field, ext)]
        required.extend((other, suffix) for other, suffix in SOURCES.values()
                        if other != field and other in pose)
        if kind != "static" or "hitmask" in pose:
            required.append(("hitmask", ".png"))
        for field, ext in required:
            path = pose.get(field)
            if not isinstance(path, str) or not path.endswith(ext) or not ASSET.fullmatch(path):
                raise ValueError(f"{pid} 缺少有效的 {field} 路径")
            components(path)
            paths[path] = pid
        if (pose.get("category") not in (None, *manifest.LEVEL)
                or pose.get("anchor") not in (None, "center", "left_edge", "right_edge", "bottom_edge")
                or pose.get("facing") not in (None, "left", "right")
                or not isinstance(pose.get("tags", []), list)
                or not all(isinstance(t, str) for t in pose.get("tags", []))
                or not all(isinstance(pose.get(k, True), bool) for k in ("loop", "menuVisible"))
                or not isinstance(pose.get("label"), (str, type(None)))):
            raise ValueError(f"{pid} 动作配置异常")
    return paths


def validate(files, key):
    docs = {n: soul.parse(files[n], n) for n in DOCS if n in files}
    soul.public(docs, key)
    for name, data in files.items():
        soul.public(name, key)
        if name not in DOCS and any(marker in data for marker in
                                     (b":\\Users\\", b":/Users/", b"/home/", b"/Users/", b"file:///",
                                      b"Authorization: Bearer ", b'"api_key":', b'"apiKey":')):
            raise ValueError("媒体含本机路径或凭据，请清理元数据")
        if key and key.encode() in data:
            raise ValueError("资源包含本机凭据")
    doc = docs["skin.json"]
    for name, pid in references(doc).items():
        if not files.get(name):
            raise ValueError(f"{pid} 缺少已发布资源 {name}，请先补齐媒体与掩码")
    persona = doc.get("persona", {})
    if (not all(isinstance(v, str) for v in doc.get("fallbacks", {}).values())
            or not all(isinstance(doc.get(k, ""), str) for k in ("version", "author"))
            or not isinstance(persona.get("systemPrompt", ""), str)
            or any(not isinstance(doc.get("theme", {}).get(k), (str, type(None)))
                   for k in ("badgeIcon", "accentColor", "cursor", "particlePreset"))):
        raise ValueError("清单字段格式异常")
    if "life.json" in docs:
        soul.check(docs["life.json"], doc["poses"])
    soul.check_lines_voice(docs.get("dialogues.json", {}),
                           dict(ttsVoiceUri=persona.get("ttsVoiceUri", ""), ttsSpeed=persona.get("ttsSpeed", 1)))
    return doc


def export_pack(store, sid, key):
    identifier(sid)
    with PUBLISH_LOCK, manifest.LOCK:
        path = manifest.path_for(store.get_config().mochidesk_dir, sid)
        doc = soul.read(path)
        if doc is None or not store.get_skin(sid):
            raise ValueError("尚无已发布的 skin.json，请先发布动作")
        root = path.parent
        files = {"skin.json": soul.encoded(doc)}
        for name in DOCS[1:]:
            extra = soul.read(root / name)
            if extra is not None:
                files[name] = soul.encoded(extra)
        soul.public(doc, key)
        names = set(references(doc))
        folders = [root, root / "sprites", root / "anims", root / "hitmasks"]
        while folders:
            folder = folders.pop()
            if redirected(folder):
                raise ValueError("资源目录重定向")
            if not folder.exists():
                continue
            for item in folder.iterdir():
                name = item.relative_to(root).as_posix()
                if item.name.startswith("."):
                    continue
                if name.startswith("sprites/") and not redirected(item) and item.is_dir():
                    folders.append(item)
                elif ASSET.fullmatch(name):
                    names.add(name)
        if len(names) + len(files) > COUNT or len(set(n.casefold() for n in names)) != len(names):
            raise ValueError("资源数量超限或重名")
        left = TOTAL - sum(map(len, files.values()))
        for name in sorted(names):
            components(name)
            soul.public(name, key)
            item = root / name
            if not contained(root, item) or not item.is_file() or not item.stat().st_size:
                raise ValueError(f"缺少已发布资源 {name}，请先补齐媒体与掩码")
            size = item.stat().st_size
            if size > left:
                raise ValueError("角色包超过 256 MiB")
            with item.open("rb") as stream:
                files[name] = stream.read(size + 1)
            if len(files[name]) != size:
                raise ValueError("读取时资源发生变更，请重新导出")
            left -= size
    validate(files, key)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def unpack(stream, key):
    if stream.seek(0, 2) > TOTAL + (8 << 20):
        raise ValueError("角色包文件过大")
    stream.seek(0)
    files, seen = {}, set()
    left = TOTAL
    try:
        with zipfile.ZipFile(stream) as archive:
            entries = archive.infolist()
            if len(entries) > COUNT:
                raise ValueError("文件数超限")
            roots = [e.filename[:-9] for e in entries if e.filename.split("/")[-1] == "skin.json"]
            if len(roots) != 1 or roots[0].count("/") > 1:
                raise ValueError("需要唯一根目录和小写 skin.json")
            prefix = roots[0]
            for entry in entries:
                raw = entry.orig_filename
                name = raw.removesuffix("/")
                components(name)
                mode = stat.S_IFMT(entry.external_attr >> 16)
                if (raw != entry.filename or not raw.startswith(prefix) or name.casefold() in seen
                        or mode not in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG)
                        or entry.flag_bits & 1 or entry.compress_type not in (0, 8)):
                    raise ValueError("角色包存在重名、链接或不支持的条目")
                seen.add(name.casefold())
                rel = raw[len(prefix):]
                if entry.is_dir():
                    if entry.file_size or (rel and not re.fullmatch(r"(?:anims|hitmasks|sprites(?:/[^/]+)*)/", rel)):
                        raise ValueError("角色包目录异常")
                    continue
                if rel not in DOCS and not ASSET.fullmatch(rel):
                    raise ValueError("角色包含非发行文件或清单大小写错误")
                limit = min(left, soul.LIMIT) if rel in DOCS else left
                if entry.file_size > limit:
                    raise ValueError("解压大小超限")
                with archive.open(entry) as source:
                    data = source.read(limit + 1)
                if len(data) > limit:
                    raise ValueError("解压大小超限")
                if not data or len(data) != entry.file_size:
                    raise ValueError("文件为空或解压大小不符")
                files[rel] = data
                left -= len(data)
    except (zipfile.BadZipFile, EOFError, zlib.error, NotImplementedError):
        raise ValueError("角色包损坏或压缩格式不支持") from None
    doc = validate(files, key)
    if prefix and prefix != doc["id"] + "/":
        raise ValueError("目录与角色 ID 不一致")
    return doc, files


def install(store, stream, key):
    doc, files = unpack(stream, key)
    with PUBLISH_LOCK, manifest.LOCK:
        root = store.get_config().mochidesk_dir
        sid = original = doc["id"]
        index = 1
        while True:
            target = manifest.path_for(root, sid).parent
            task = store._skin_file_path(sid)
            if not any(p.exists() or redirected(p) for p in
                       (target, task, store.removed_marker(sid), store.resolve_workspace_dir() / sid)):
                break
            index += 1
            sid = f"{original}_{index}"
        doc["id"] = sid
        files["skin.json"] = soul.encoded(doc)
        if sum(map(len, files.values())) > TOTAL:
            raise ValueError("重命名后角色包超限")
        skin = SkinTaskFile(skin_id=sid, name=doc.get("name") or sid)
        manifest.merge(skin, doc)
        SkinTaskFile.model_validate(skin.model_dump())
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".import-") as temp:
            stage = Path(temp) / sid
            for name, data in files.items():
                dst = stage / name
                dst.parent.mkdir(parents=True, exist_ok=True)
                with dst.open("xb") as out:
                    out.write(data)
            if any(p.exists() or redirected(p) for p in (target, task)):
                raise ValueError("目标已变化，请重试")
            safe_files.retry(lambda: stage.rename(target), target)
            try:
                store.save_skin(skin)
            except Exception:
                safe_files.retry(lambda: target.rename(stage), target)
                raise
        return {"skin_id": sid, "renamed": sid != original}
