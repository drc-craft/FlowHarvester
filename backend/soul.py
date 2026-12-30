"""Read-only snapshots and transactional edits of the three public documents."""
import hashlib
import json
import re
from copy import deepcopy
from pathlib import Path

from jsonschema import ValidationError

from . import manifest, safe_files
from .life_contract import validate_life
from .paths import redirected

LIMIT = 4 << 20
EXAMPLE = json.loads((Path(__file__).resolve().parents[1] / "docs/life.example.json").read_text("utf8"))
EVENTS = ("startup_greeting", "touch_head", "poke_body", "touch_angry", "touch_soothe",
          "life_morning", "life_afternoon", "life_evening", "life_back", "life_rest", "life_late")
PRIVATE = re.compile(r"^key$|aikey|apikey|accesskey|secret|password|passwd|credential|token|authorization|cookie|privatekey")
UNSAFE = re.compile(r"(?i)(?:[a-z]:[\\/](?!/)|\\\\|file:|(?:^|[\s=])(?:/|~/)\S|://[^/\s]+:[^/\s]+@|"
                    r"\bsk-[\w-]{8,}|bearer\s+\S+|(?:api[_-]?key|token|password|secret)\s*[:=])")


def public(value, key=""):
    if isinstance(value, dict):
        for field, item in value.items():
            if PRIVATE.search(re.sub("[^a-z]", "", field.lower())):
                raise ValueError("包含敏感字段，请移除后重试")
            public(field, key)
            public(item, key)
    elif isinstance(value, list):
        for item in value:
            public(item, key)
    elif isinstance(value, str) and (UNSAFE.search(value) or (key and key in value)):
        raise ValueError("包含凭据或本机路径，请移除后重试")


def encoded(doc):
    data = (json.dumps(doc, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()
    if len(data) > LIMIT:
        raise ValueError("清单超过 4 MiB")
    return data


def parse(data, name):
    def unique(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError("重复字段")
        return result
    try:
        doc = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique)
        if not isinstance(doc, dict):
            raise ValueError
        encoded(doc)
        return doc
    except (ValueError, RecursionError):
        raise ValueError(f"{name} 不是有效的 JSON 对象或超限") from None


def read(path):
    if redirected(path):
        raise ValueError(f"{path.name} 禁止重定向")
    if path.exists():
        with path.open("rb") as stream:
            data = stream.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ValueError(f"{path.name} 超限")
        return parse(data, path.name)


def check(life, poses):
    try:
        validate_life(life, poses)
    except ValidationError as exc:
        raise ValueError(f"life.json {exc.json_path} 不符合规则（{exc.validator}）") from None


def guard(path, doc):
    life = read(path.with_name("life.json"))
    if life is not None:
        check(life, doc.get("poses", {}))


def validate(value, poses):
    if not isinstance(value, dict) or set(value) != {"life", "dialogues", "voice"}:
        raise ValueError("需要 life、dialogues 和 voice")
    check(value["life"], poses)
    check_lines_voice(value["dialogues"], value["voice"])
    encoded(value["life"])


def check_lines_voice(lines, voice):
    if not isinstance(lines, dict):
        raise ValueError("台词须为对象")
    for event in EVENTS:
        if event in lines and (not isinstance(lines[event], list)
                               or not all(isinstance(s, str) for s in lines[event])):
            raise ValueError(f"{event} 须为文本数组")
    if (not isinstance(voice, dict) or set(voice) != {"ttsVoiceUri", "ttsSpeed"}
            or not isinstance(voice["ttsVoiceUri"], str)
            or type(voice["ttsSpeed"]) not in (float, int) or not .5 <= voice["ttsSpeed"] <= 2):
        raise ValueError("音色须为文本，语速范围 0.5～2")
    encoded(lines)


def template(pid):
    return dict(version=1, active_preset="classic", presets=deepcopy(EXAMPLE["presets"]),
                intents={"default": {"description": "默认动作", "pose_ids": [pid]}},
                reactions={k: {"intent": "default"} for k in ("idle", "warn", "angry", "comfort")},
                lorebook=[], routines=[])


def snapshot(store, sid, key):
    path = manifest.path_for(store.get_config().mochidesk_dir, sid)
    doc = read(path)
    skin = store.get_skin(sid)
    if not skin:
        raise ValueError("角色不存在")
    draft = doc is None
    poses = [p.pose_id for p in skin.poses] if draft else list(doc.get("poses", {}))
    if not poses:
        raise ValueError("请先添加一个动作")
    life, lines = (read(path.with_name(n + ".json")) for n in ("life", "dialogues"))
    if draft and (life is not None or lines is not None):
        raise ValueError("存在无 skin.json 的灵魂或台词，请先核对目录")
    persona = (doc or {}).get("persona", {})
    pid = (doc or {}).get("defaultPose", poses[0])
    value = dict(life=life if life is not None else template(pid),
                 dialogues=lines if lines is not None else {},
                 voice=dict(ttsVoiceUri=persona.get("ttsVoiceUri", ""), ttsSpeed=persona.get("ttsSpeed", 1)))
    if draft:
        value = getattr(skin, "soul_draft", value)
    public(value, key)
    validate(value, poses)
    stamp = json.dumps([str(path), doc, life, lines, poses, value], ensure_ascii=False).encode()
    return dict(value=value, revision=hashlib.sha256(stamp).hexdigest(), draft=draft,
                poses=poses, events=EVENTS, presets=EXAMPLE["presets"]), skin, path, doc


def commit(path, doc, value):
    validate(value, doc["poses"])
    doc.setdefault("persona", {}).update(value["voice"])
    encoded(doc)
    safe_files.commit_json({path.with_name("life.json"): value["life"],
                            path.with_name("dialogues.json"): value["dialogues"], path: doc})


def save(store, sid, payload, key):
    from .storage import PUBLISH_LOCK
    with PUBLISH_LOCK, manifest.LOCK:
        current, skin, path, doc = snapshot(store, sid, key)
        if current["revision"] != payload.get("revision"):
            raise ValueError("角色已在外部变更，请保留草稿并重新打开")
        value = payload.get("value")
        public(value, key)
        validate(value, current["poses"])
        # Only the exposed event banks pass through the browser's number representation.
        saved = current["value"]["dialogues"]
        value["dialogues"].update({k: v for k, v in saved.items() if k not in EVENTS})
        if doc is None:
            if len({pid for intent in value["life"]["intents"].values() for pid in intent["pose_ids"]}) != 1:
                raise ValueError("首次发布前只能引用同一个动作，其他动作发布后再扩充意图")
            skin.soul_draft = value
            store.save_skin(skin)
        else:
            commit(path, doc, value)
        return {"draft": doc is None}
