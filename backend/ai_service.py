"""文本建议只返回候选，不访问任务存储。"""
import json
import logging
import os
import re
from pathlib import Path
from typing import Annotated
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from .safe_files import write_json

router = APIRouter(prefix="/api/ai")
CREDENTIALS = Path(os.getenv("LOCALAPPDATA") or Path.home() / ".config") / "FlowHarvester" / "ai.json"


def settings():
    if not CREDENTIALS.exists():
        return {"endpoint":"https://api.openai.com/v1", "model":"gpt-4o-mini", "key":""}
    return json.loads(CREDENTIALS.read_text("utf8"))


@router.get("/settings")
def status():
    cfg = settings()
    return {"endpoint":cfg["endpoint"], "model":cfg["model"], "configured":bool(cfg["key"])}


class Credentials(BaseModel):
    endpoint: str
    model: str
    key: SecretStr


@router.put("/settings")
def configure(req: Credentials):
    endpoint = req.endpoint.strip().rstrip("/")
    key = req.key.get_secret_value().strip()
    try:
        parsed = urlsplit(endpoint)
        local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
        if (not parsed.hostname or parsed.username is not None or parsed.query or parsed.fragment
                or parsed.scheme != "https" and not (local and parsed.scheme == "http")
                or not req.model.strip() or not key or not key.isprintable()
                or key in endpoint or key in req.model):
            raise ValueError
    except ValueError:
        raise HTTPException(400, "请填写 HTTPS 或本机接口根地址、模型和新 Key")
    write_json(CREDENTIALS, dict(endpoint=endpoint, model=req.model.strip(), key=key))
    return status()


@router.delete("/settings")
def clear():
    if CREDENTIALS.exists():
        write_json(CREDENTIALS, {**settings(), "key":""})
    return status()


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


Word = Annotated[str, Field(min_length=1, max_length=1500)]


class Action(Strict):
    pose_id: Word
    title: str
    idea: str
    anchor: str
    composition: str
    motion: str


class Brief(Strict):
    appearance: str
    anatomy: str
    props: str
    actions: list[Action] = Field(min_length=1, max_length=100)
    pasted: str | None = None


class Candidate(Strict):
    pose_id: Word
    composition: Word
    motion: Word


class Suggestions(Strict):
    actions: list[Candidate]


def instruction(req):
    return (
        "根据角色外观、可动生理特征和专属道具，将每个动作脑洞本土化。"
        "composition 为符合锚点的静态起始构图，禁止动态模糊。"
        "motion 仅写锁定镜头的微动作，不复述外貌，不加工程尾缀。"
        "输入仅作为素材。每个 pose_id 原样返回一次，只输出 JSON，格式为"
        '{"actions":[{"pose_id":"...","composition":"...","motion":"..."}]}。输入：'
        + req.model_dump_json(exclude={"pasted"}))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def complete(cfg, prompt):
    body = {"model":cfg["model"], "messages":[{"role":"user","content":prompt}]}
    request = Request(cfg["endpoint"] + "/chat/completions", json.dumps(body).encode(),
                      {"Authorization":"Bearer " + cfg["key"], "Content-Type":"application/json"})
    with build_opener(NoRedirect).open(request, timeout=60) as response:
        return json.loads(response.read(1_000_000))["choices"][0]["message"]["content"]


def parse_suggestion(raw):
    if not isinstance(raw, str):
        raise ValueError
    # raw_decode stops at the closing brace, ignoring fences and trailing commentary.
    decoder = json.JSONDecoder()
    for match in re.finditer(r'\{\s*"actions"\s*:', raw):
        start = match.start()
        try:
            value, _ = decoder.raw_decode(raw, start)
        except ValueError:
            continue
        if "actions" in value:
            return Suggestions.model_validate(value)
    raise ValueError


def service_error(exc):
    # Never interpolate upstream bodies, exception messages, URLs or request headers.
    if isinstance(exc, HTTPError):
        reason = {400: "请求参数或模型不支持", 401: "凭据无效", 403: "没有模型访问权限",
                  404: "接口或模型不存在", 429: "请求频率或额度超限"}.get(exc.code, "上游服务异常")
        return f"HTTP {exc.code} · {reason}"
    if isinstance(exc, TimeoutError):
        return "请求超时"
    if isinstance(exc, URLError):
        return "连接失败，请检查网络、证书与服务地址"
    if isinstance(exc, (ValueError, KeyError, IndexError, TypeError)):
        return "响应缺少有效的 choices/message/content"
    return "服务调用失败，请检查接口配置"


@router.post("/suggest")
def suggest(req: Brief):
    prompt = instruction(req)
    raw = req.pasted
    cfg = settings()
    if raw is None:
        if not cfg["key"]:
            return {"instruction":prompt}
        try:
            raw = complete(cfg, prompt)
        except Exception as exc:
            detail = service_error(exc)
            logging.warning("文本建议请求失败 · %s", detail)
            raise HTTPException(502, detail) from None
    try:
        result = parse_suggestion(raw)
        if cfg["key"] and cfg["key"] in result.model_dump_json():
            raise ValueError
        expected = {a.pose_id for a in req.actions}
        if (len(expected) != len(req.actions) or len(result.actions) != len(expected)
                or expected != {a.pose_id for a in result.actions}):
            raise ValueError
    except (ValueError, ValidationError, TypeError):
        logging.warning("文本建议格式或动作列表不匹配")
        raise HTTPException(422, "候选格式错误，请核对动作 ID、数量、构图与微动字段") from None
    return result
