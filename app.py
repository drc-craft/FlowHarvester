from __future__ import annotations

import argparse
import asyncio
import json
import re
import threading
import webbrowser
from contextlib import asynccontextmanager
from typing import Optional

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend import alignment, ai_service, routes_soul, manifest, library, routes_media, routes_workspace
from backend import stickers
from backend.routes_workspace import event_bus, storage, watcher
from backend.safe_files import TargetBusy
from backend.storage import BASE_DIR, MissingSkin

STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    event_bus.bind_loop(asyncio.get_running_loop())
    storage.initialize()
    watcher.sync_with_config()
    yield
    watcher.shutdown()


app = FastAPI(title="Flow Harvester", version="0.1.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.include_router(routes_workspace.router)
app.include_router(routes_media.router)
app.include_router(library.router)
app.include_router(ai_service.router)
app.include_router(alignment.router)
app.include_router(routes_soul.router)
app.include_router(stickers.router)


@app.get("/", response_class=HTMLResponse)
async def index():
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        return HTMLResponse("<h1>Flow Harvester 前端尚未构建</h1>", status_code=500)
    # New pages always request the exact JS and CSS versions on disk.
    def version(match):
        name = match.group(1)
        return f"/static/{name}?v={(STATIC_DIR / name).stat().st_mtime_ns}"

    page = index_file.read_text(encoding="utf-8").replace("<!-- soul-panel -->", (STATIC_DIR / "soul.html").read_text("utf8"))
    page = page.replace("<!-- stickers-panel -->", (STATIC_DIR / "stickers.html").read_text("utf8"))
    html = re.sub(r'/static/((?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_-]+\.(?:js|css))', version, page)
    return HTMLResponse(html, headers={"Cache-Control": "no-store, max-age=0"})


@app.exception_handler(MissingSkin)
async def missing_response(request, exc):
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(TargetBusy)
async def busy_response(request, exc):
    return JSONResponse(status_code=409, content={"detail": str(exc), "target": str(exc.path)})


@app.get("/api/events")
async def sse_events(request: Request, skin_id: Optional[str] = None):
    """SSE 实时推送归档与转码状态"""
    if skin_id and not re.fullmatch(r"[a-zA-Z0-9_-]+", skin_id):
        return JSONResponse(status_code=400, content={"detail": "无效皮肤 ID"})
    queue = event_bus.subscribe()

    async def event_stream():
        try:
            yield f"data: {json.dumps({'type': 'connected'}, ensure_ascii=False)}\n\n"
            last_revision = None
            loop = asyncio.get_running_loop()
            check_at = loop.time()
            while True:
                if await request.is_disconnected():
                    break
                if skin_id and loop.time() >= check_at:
                    check_at = loop.time() + 2.5
                    try:
                        target_path = manifest.path_for(storage.get_config().mochidesk_dir, skin_id)
                        stamp = str(target_path.stat().st_mtime_ns) if target_path.exists() else ""
                    except (ValueError, OSError):
                        continue
                    if (target_path, stamp) != last_revision:
                        switched = last_revision is not None and last_revision[0] != target_path
                        last_revision = (target_path, stamp)
                        notice = {"type": "manifest_revision", "revision": stamp, "switched": switched}
                        yield f"data: {json.dumps(notice)}\n\n"
                try:
                    timeout = max(0.01, check_at - loop.time()) if skin_id else 20
                    msg = await asyncio.wait_for(queue.get(), timeout=timeout)
                    yield f"data: {json.dumps(msg, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            event_bus.unsubscribe(queue)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


def main() -> None:
    parser = argparse.ArgumentParser(description="Flow Harvester 本地桌宠资产工作台")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="启动时不自动打开浏览器")
    parser.add_argument("--migrate-skin", metavar="ID", help="备份并补齐本地配置、角色任务和目标清单缺失字段后退出")
    args = parser.parse_args()
    if args.migrate_skin:
        changed = storage.migrate(args.migrate_skin)
        print("已迁移" if changed else "无需迁移", *changed)
        return

    url = f"http://{args.host}:{args.port}"
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
