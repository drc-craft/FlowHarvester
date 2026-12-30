"""Explicit editor actions. Candidate generation never calls save."""
import json
import re
from contextlib import contextmanager
from copy import deepcopy

from fastapi import APIRouter, HTTPException, Response, UploadFile
from pydantic import ValidationError

from . import ai_service, manifest, mochipack, soul
from .routes_workspace import storage

router = APIRouter(prefix="/api")


@contextmanager
def errors():
    try:
        yield
    except (ValidationError, TypeError, KeyError, RecursionError, UnicodeError, AttributeError):
        raise HTTPException(422, "清单字段或候选格式错误，请检查 JSON") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except OSError:
        raise HTTPException(400, "无法读写角色文件，请检查目录、文件名和权限") from None


@router.get("/skins/{sid}/soul")
def get_soul(sid: str):
    with errors(), manifest.LOCK:
        return soul.snapshot(storage, sid, ai_service.settings()["key"])[0]


@router.put("/skins/{sid}/soul")
def save_soul(sid: str, payload: dict):
    with errors():
        return soul.save(storage, sid, payload, ai_service.settings()["key"])


@router.post("/skins/{sid}/soul/suggest")
def suggest(sid: str, payload: dict):
    with errors():
        cfg = ai_service.settings()
        with manifest.LOCK:
            current = soul.snapshot(storage, sid, cfg["key"])[0]
        value = deepcopy(payload["value"])
        soul.public(value, cfg["key"])
        soul.public(payload.get("idea", ""), cfg["key"])
        soul.validate(value, current["poses"])
        life = value["life"]
        preset = life["presets"][life["active_preset"]]
        brief = dict(persona_prompt=preset.get("persona_prompt", ""),
                     example_dialogues=preset.get("example_dialogues", []),
                     dialogues={k: value["dialogues"].get(k, []) for k in soul.EVENTS})
        prompt = ("为桌宠「" + preset["name"] + "」润色人设（2000 字内）、示例对话"
                  "（最多 10 组，每组仅 user 和 assistant，各为非空白字符串，各 120 字内）和事件台词（字符串数组）。"
                  "只返回同结构 JSON，保留事件键。创作方向：" + payload.get("idea", "") +
                  "\n" + json.dumps(brief, ensure_ascii=False))
        raw = payload.get("pasted")
        if raw is None:
            if not cfg["key"]:
                return {"instruction": prompt}
            try:
                raw = ai_service.complete(cfg, prompt)
            except Exception as exc:
                raise HTTPException(502, ai_service.service_error(exc)) from None
        raw = re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", raw.strip(), flags=re.I)
        result = soul.parse(raw.encode(), "候选")
        soul.public(result, cfg["key"])
        if (set(result) != set(brief) or not isinstance(result["dialogues"], dict)
                or set(result["dialogues"]) - set(soul.EVENTS)):
            raise ValueError("候选须包含 persona_prompt、example_dialogues 和约定的 dialogues")
        value["dialogues"].update(result.pop("dialogues"))
        preset.update(result)
        soul.validate(value, current["poses"])
        return {"value": value}


@router.get("/skins/{sid}/mochipack")
def download(sid: str):
    with errors():
        data = mochipack.export_pack(storage, sid, ai_service.settings()["key"])
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{sid}.mochipack"',
                                 "Cache-Control": "no-store"})


@router.post("/mochipack")
def upload(file: UploadFile):
    if not (file.filename or "").lower().endswith(".mochipack"):
        raise HTTPException(400, "请选择 .mochipack 文件")
    with errors():
        return mochipack.install(storage, file.file, ai_service.settings()["key"])
