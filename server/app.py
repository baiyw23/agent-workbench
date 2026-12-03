"""HTTP API and the workbench page."""

from __future__ import annotations

import asyncio
import io
import json
import secrets
import shutil
import uuid
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from . import auth, config, db, runner, workspace

WEB = Path(__file__).resolve().parents[1] / "web"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    data = config.data_dir()
    data.mkdir(parents=True, exist_ok=True)
    db.init(data / "workbench.db")
    db.fail_orphans(now())
    auth.seed_test_account(now())
    yield


app = FastAPI(title="云端 Agent 助手工作台", lifespan=lifespan)


class SessionCreate(BaseModel):
    title: str = Field(default="未命名会话", max_length=80)


class MessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=20000)


class SessionUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=80)


class AuthBody(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
    password: str = Field(min_length=6, max_length=64)


def _public_user(user: dict) -> dict:
    return {"id": user["id"], "username": user["username"]}


def _read_token(request: Request) -> str:
    header = request.headers.get("authorization") or ""
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.cookies.get(auth.TOKEN_COOKIE, "")


def current_user(request: Request) -> dict:
    token = _read_token(request)
    user = db.user_by_token(token) if token else None
    if user is None:
        raise HTTPException(status_code=401, detail="请先登录")
    return user


def _set_login(response: Response, user_id: str) -> dict:
    token = secrets.token_urlsafe(32)
    db.create_login_token(user_id, token, now())
    response.set_cookie(
        auth.TOKEN_COOKIE,
        token,
        max_age=auth.TOKEN_MAX_AGE,
        httponly=True,
        samesite="lax",
        path="/",
    )
    user = db.user_by_token(token)
    return _public_user(user or {"id": user_id, "username": ""})


def _require_session(session_id: str, user: dict) -> dict:
    session = db.get_session(session_id)
    if session is None or session.get("user_id") != user["id"]:
        raise HTTPException(status_code=404, detail="会话不存在")
    return session


@app.get("/")
def index():
    return FileResponse(WEB / "index.html", media_type="text/html; charset=utf-8")


@app.get("/api/health")
def health():
    binary = config.agent_bin()
    return {
        "ok": True,
        "agentMode": config.agent_mode(),
        "agentBin": binary,
        "agentBinFound": shutil.which(binary) is not None or Path(binary).exists(),
        "model": config.agent_model(),
        "wire": config.agent_wire(),
        "baseUrlConfigured": bool(config.agent_base_url()),
        "apiKeyConfigured": bool(config.agent_api_key()),
    }


@app.post("/api/auth/register")
def register(body: AuthBody, response: Response):
    username = body.username.strip()
    if db.user_by_username(username) is not None:
        raise HTTPException(status_code=409, detail="这个用户名已经注册过")
    user_id = uuid.uuid4().hex
    db.create_user(user_id, username, auth.hash_password(body.password), now())
    return {"user": _set_login(response, user_id)}


@app.post("/api/auth/login")
def login(body: AuthBody, response: Response):
    found = db.user_by_username(body.username.strip())
    if found is None or not auth.verify_password(body.password, found["password_hash"]):
        raise HTTPException(status_code=401, detail="用户名或密码不正确")
    return {"user": _set_login(response, found["id"])}


@app.post("/api/auth/logout")
def logout(request: Request, response: Response):
    token = _read_token(request)
    if token:
        db.delete_login_token(token)
    response.delete_cookie(auth.TOKEN_COOKIE, path="/")
    return {"ok": True}


@app.get("/api/auth/me")
def me(user: dict = Depends(current_user)):
    return {"user": _public_user(user)}


@app.get("/api/sessions")
def list_sessions(user: dict = Depends(current_user)):
    return {"sessions": db.list_sessions(user["id"])}


@app.post("/api/sessions")
def create_session(body: SessionCreate, user: dict = Depends(current_user)):
    session_id = uuid.uuid4().hex[:12]
    title = body.title.strip() or "未命名会话"
    db.create_session(session_id, title, now(), user["id"])
    workspace.ensure(session_id)
    return db.get_session(session_id)


@app.get("/api/sessions/{session_id}")
def get_session(session_id: str, user: dict = Depends(current_user)):
    session = _require_session(session_id, user)
    return {
        "session": session,
        "messages": db.list_messages(session_id),
        "events": db.list_events(session_id),
        "files": workspace.list_files(session_id),
        "uploads": db.list_uploads(session_id),
    }


@app.patch("/api/sessions/{session_id}")
def rename_session(session_id: str, body: SessionUpdate, user: dict = Depends(current_user)):
    _require_session(session_id, user)
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="会话名称不能为空")
    db.touch(session_id, now(), title=title[:80])
    return db.get_session(session_id)


@app.delete("/api/sessions/{session_id}")
def delete_session(session_id: str, user: dict = Depends(current_user)):
    _require_session(session_id, user)
    runner.cancel(session_id)
    db.delete_session(session_id)
    workspace.remove(session_id)
    return {"ok": True}


@app.post("/api/sessions/{session_id}/messages")
def post_message(session_id: str, body: MessageCreate, user: dict = Depends(current_user)):
    session = _require_session(session_id, user)
    if session["status"] == "running" or runner.is_running(session_id):
        raise HTTPException(status_code=409, detail="这个会话正在执行，请等待结束或取消")
    content = body.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="消息不能为空")
    db.add_message(session_id, "user", content, now())
    if session["title"] in {"未命名会话", "新会话"}:
        db.touch(session_id, now(), title=content[:24])
    try:
        run_id = runner.start(session_id, content)
    except runner.BusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"runId": run_id, "session": db.get_session(session_id)}


@app.post("/api/sessions/{session_id}/cancel")
def cancel_session(session_id: str, user: dict = Depends(current_user)):
    _require_session(session_id, user)
    stopped = runner.cancel(session_id)
    return {"ok": True, "stopped": stopped}


@app.get("/api/sessions/{session_id}/stream")
async def stream(session_id: str, after: int = 0, user: dict = Depends(current_user)):
    _require_session(session_id, user)

    async def generate():
        cursor = after
        while True:
            events = db.list_events(session_id, after=cursor, limit=100)
            if events:
                for event in events:
                    cursor = event["id"]
                    yield f"id: {cursor}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
                continue
            current = db.get_session(session_id)
            if current is None or current["status"] != "running":
                yield "event: idle\ndata: {}\n\n"
                return
            await asyncio.sleep(0.3)

    return StreamingResponse(generate(), media_type="text/event-stream; charset=utf-8")


@app.get("/api/sessions/{session_id}/files")
def list_files(session_id: str, user: dict = Depends(current_user)):
    _require_session(session_id, user)
    return {"files": workspace.list_files(session_id)}


@app.post("/api/sessions/{session_id}/files")
async def upload_files(session_id: str, file: list[UploadFile] = File(...), user: dict = Depends(current_user)):
    _require_session(session_id, user)
    saved = []
    for item in file:
        name = Path(item.filename or "").name
        if not name or name in {".", ".."} or name.startswith("."):
            raise HTTPException(status_code=400, detail="文件名不合法")
        try:
            target = workspace.resolve(session_id, name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        size = 0
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as handle:
            while True:
                chunk = await item.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > workspace.MAX_UPLOAD_BYTES:
                    handle.close()
                    target.unlink(missing_ok=True)
                    raise HTTPException(status_code=413, detail="单个文件不能超过 20MB")
                handle.write(chunk)
        db.add_upload(session_id, name, now())
        saved.append(name)
    return {"files": saved}


@app.get("/api/sessions/{session_id}/files/content")
def download_file(session_id: str, path: str, user: dict = Depends(current_user)):
    _require_session(session_id, user)
    try:
        target = workspace.resolve(session_id, path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(target, filename=target.name)


@app.get("/api/sessions/{session_id}/archive")
def download_archive(session_id: str, user: dict = Depends(current_user)):
    _require_session(session_id, user)
    base = workspace.ensure(session_id)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in workspace.list_files(session_id):
            archive.write(base / item["path"], arcname=item["path"])
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{session_id}.zip"'},
    )
