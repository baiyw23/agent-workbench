import io
import time
import zipfile

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKBENCH_DATA", str(tmp_path))
    monkeypatch.setenv("AGENT_MODE", "script")
    monkeypatch.setenv("AGENT_TIMEOUT_SEC", "30")
    monkeypatch.setenv("AGENT_API_KEY", "sk-secret-value")
    monkeypatch.setenv("AGENT_BASE_URL", "https://example.test/v1")
    from server.app import app

    with TestClient(app) as test_client:
        logged_in = test_client.post(
            "/api/auth/login",
            json={"username": "tester", "password": "tester123"},
        )
        assert logged_in.status_code == 200
        yield test_client


def _wait(client, session_id, timeout=8):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = client.get(f"/api/sessions/{session_id}").json()
        if last["session"]["status"] != "running":
            return last
        time.sleep(0.05)
    raise AssertionError(last)


def test_health_hides_secret(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["agentMode"] == "script"
    assert body["apiKeyConfigured"] is True
    assert "sk-secret-value" not in response.text


def test_config_does_not_embed_secret(monkeypatch):
    monkeypatch.setenv("AGENT_API_KEY", "sk-secret-value")
    monkeypatch.setenv("AGENT_BASE_URL", "https://example.test/v1")
    monkeypatch.setenv("AGENT_MODEL", "demo-model")
    from server.opencode_config import build, command

    text = str(build())
    assert "sk-secret-value" not in text
    assert "{env:AGENT_API_KEY}" in text
    cmd = command("opencode", "/work", "hello", None)
    assert "--model" in cmd and "exam/default" in cmd
    assert "sk-secret-value" not in " ".join(cmd)


def test_two_sessions_code_then_revision_and_report(client, tmp_path):
    coding = client.post("/api/sessions", json={"title": "未命名会话"}).json()
    notes = client.post("/api/sessions", json={"title": "材料整理"}).json()
    assert coding["id"] != notes["id"]

    sent = client.post(
        f"/api/sessions/{coding['id']}/messages",
        json={"content": "请开发一个词频小工具，写成 wordcount.py，并写一份用法说明。"},
    )
    assert sent.status_code == 200
    first = _wait(client, coding["id"])
    assert first["session"]["status"] == "idle"
    assert first["session"]["title"].startswith("请开发一个词频小工具")
    paths = {item["path"] for item in first["files"]}
    assert "wordcount.py" in paths
    assert "用法说明.md" in paths
    assert any(message["role"] == "assistant" and "wordcount.py" in message["content"] for message in first["messages"])

    sample = client.post(
        f"/api/sessions/{coding['id']}/files",
        files={"file": ("sample.txt", "Apple, apple! banana banana".encode("utf-8"), "text/plain")},
    )
    assert sample.status_code == 200
    script = client.get(f"/api/sessions/{coding['id']}/files/content", params={"path": "wordcount.py"})
    assert script.status_code == 200
    assert "sk-secret-value" not in script.text

    revised = client.post(
        f"/api/sessions/{coding['id']}/messages",
        json={"content": "请修改这个工具：忽略标点，合并大小写，次数相同时按字母序排列。"},
    )
    assert revised.status_code == 200
    second = _wait(client, coding["id"])
    source = client.get(f"/api/sessions/{coding['id']}/files/content", params={"path": "wordcount.py"}).text
    assert "word.lower()" in source

    upload = client.post(
        f"/api/sessions/{notes['id']}/files",
        files=[
            ("file", ("会议记录.txt", "结论：接口下周冻结。\n待办：补齐错误码说明。\n风险：第三方超时没有重试。\n".encode("utf-8"), "text/plain")),
            ("file", ("需求摘录.md", "结论：工作台只需单用户。\n".encode("utf-8"), "text/plain")),
        ],
    )
    assert upload.status_code == 200
    client.post(
        f"/api/sessions/{notes['id']}/messages",
        json={"content": "请分析这些材料，整理一份纪要报告。"},
    )
    report_state = _wait(client, notes["id"])
    report_paths = {item["path"] for item in report_state["files"]}
    assert "纪要报告.md" in report_paths
    assert "wordcount.py" not in report_paths
    report = client.get(
        "/api/sessions/" + notes["id"] + "/files/content",
        params={"path": "纪要报告.md"},
    ).text
    assert "接口下周冻结" in report
    assert "工作台只需单用户" in report

    archive = client.get(f"/api/sessions/{notes['id']}/archive")
    assert archive.status_code == 200
    with zipfile.ZipFile(io.BytesIO(archive.content)) as bundle:
        assert "纪要报告.md" in bundle.namelist()

    listing = client.get("/api/sessions").json()["sessions"]
    assert {item["id"] for item in listing} >= {coding["id"], notes["id"]}

    escaped = client.get(f"/api/sessions/{coding['id']}/files/content", params={"path": "../workbench.db"})
    assert escaped.status_code == 400
    missing = client.get(f"/api/sessions/missing/files")
    assert missing.status_code == 404


def test_reject_concurrent_run_and_cancel(client, monkeypatch):
    monkeypatch.setenv("FAKE_AGENT_SLEEP", "2")
    created = client.post("/api/sessions", json={"title": "慢任务"}).json()
    first = client.post(f"/api/sessions/{created['id']}/messages", json={"content": "请开发一个词频小工具"})
    assert first.status_code == 200
    second = client.post(f"/api/sessions/{created['id']}/messages", json={"content": "请再改一版"})
    assert second.status_code == 409
    cancelled = client.post(f"/api/sessions/{created['id']}/cancel")
    assert cancelled.status_code == 200
    finished = _wait(client, created["id"])
    assert finished["session"]["status"] == "idle"
    assert any("取消" in message["content"] for message in finished["messages"])


def test_page_is_served(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "云端 Agent 助手工作台" in page.text
    assert "测试账号 tester" not in page.text
    assert "登录后只看自己的会话" not in page.text
    assert ">交给助手<" not in page.text
    assert "同一个会话里可以接着提修改意见" not in page.text
    assert "凭据已配置" not in page.text
    assert 'aria-label="发送"' in page.text
    assert 'aria-label="上传文件"' in page.text


def test_login_scopes_history_and_blocks_other_users(client):
    mine = client.post("/api/sessions", json={"title": "我的历史"}).json()
    client.cookies.clear()
    assert client.get("/api/sessions").status_code == 401

    registered = client.post(
        "/api/auth/register",
        json={"username": "other_user", "password": "secret12"},
    )
    assert registered.status_code == 200
    assert registered.json()["user"]["username"] == "other_user"
    assert client.get(f"/api/sessions/{mine['id']}").status_code == 404
    assert client.get("/api/sessions").json()["sessions"] == []

    again = client.post(
        "/api/auth/register",
        json={"username": "other_user", "password": "secret12"},
    )
    assert again.status_code == 409

    client.cookies.clear()
    wrong = client.post("/api/auth/login", json={"username": "tester", "password": "wrong-password"})
    assert wrong.status_code == 401
    restored = client.post("/api/auth/login", json={"username": "tester", "password": "tester123"})
    assert restored.status_code == 200
    titles = {item["title"] for item in client.get("/api/sessions").json()["sessions"]}
    assert "我的历史" in titles
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").status_code == 401


def test_rename_and_uploaded_files_are_separate(client):
    created = client.post("/api/sessions", json={"title": "未命名会话"}).json()
    renamed = client.patch(f"/api/sessions/{created['id']}", json={"title": "词频工具"})
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "词频工具"
    uploaded = client.post(
        f"/api/sessions/{created['id']}/files",
        files={"file": ("sample.txt", "Apple apple".encode("utf-8"), "text/plain")},
    )
    assert uploaded.status_code == 200
    client.post(
        f"/api/sessions/{created['id']}/messages",
        json={"content": "请开发一个词频小工具，写成 wordcount.py。"},
    )
    finished = _wait(client, created["id"])
    upload_names = {item["path"] for item in finished["uploads"]}
    workspace_names = {item["path"] for item in finished["files"]}
    assert upload_names == {"sample.txt"}
    assert "wordcount.py" in workspace_names
    assert "wordcount.py" not in upload_names
    assert any(event["kind"] == "thought" for event in finished["events"])
    assert "```python" in finished["messages"][-1]["content"]
