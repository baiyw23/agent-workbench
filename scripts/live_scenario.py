"""Exercise two real sessions: build a tool, revise it, then summarize uploaded notes."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import config  # noqa: E402  loads .env without printing it
DATA = ROOT / "demo" / "live-scenario"
EVIDENCE = ROOT / "demo" / "evidence"
MATERIALS = ROOT / "demo" / "materials"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_idle(client: httpx.Client, session_id: str, seconds: int = 240) -> dict:
    deadline = time.time() + seconds
    last = None
    while time.time() < deadline:
        last = client.get(f"/api/sessions/{session_id}").json()
        if last["session"]["status"] != "running":
            return last
        time.sleep(2)
    raise RuntimeError("会话没有在时限内结束")


def main() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["AGENT_MODE"] = "opencode"
    env["WORKBENCH_DATA"] = str(DATA)
    env["AGENT_TIMEOUT_SEC"] = "240"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    port = free_port()
    log_path = EVIDENCE / "live-scenario.log"
    log_handle = log_path.open("w", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.app:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT),
        env=env,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
    )
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30, trust_env=False) as client:
            health = None
            for _ in range(40):
                if process.poll() is not None:
                    raise RuntimeError(log_path.read_text(encoding="utf-8", errors="replace")[-2000:])
                try:
                    response = client.get("/api/health")
                    if response.status_code == 200:
                        health = response.json()
                        break
                except httpx.HTTPError:
                    time.sleep(0.25)
            if not health or not health.get("apiKeyConfigured") or not health.get("agentBinFound"):
                raise RuntimeError("真实模型或 OpenCode 没有准备好")
            username = os.environ.get("WORKBENCH_TEST_USER", "tester")
            password = os.environ.get("WORKBENCH_TEST_PASSWORD", "tester123")
            logged = client.post("/api/auth/login", json={"username": username, "password": password})
            if logged.status_code != 200:
                raise RuntimeError("测试账号登录失败")

            coding = client.post("/api/sessions", json={"title": "未命名会话"}).json()
            client.post(
                f"/api/sessions/{coding['id']}/messages",
                json={"content": "请开发一个词频小工具，只使用 Python 标准库，写成 wordcount.py。它读取一个文本文件，统计英文单词出现次数，按次数从高到低输出。不要安装依赖。"},
            )
            first = wait_idle(client, coding["id"])
            if first["session"]["status"] != "idle":
                raise RuntimeError(first["messages"][-1]["content"][:500])
            source = client.get(
                f"/api/sessions/{coding['id']}/files/content", params={"path": "wordcount.py"}
            )
            if source.status_code != 200 or "def " not in source.text and "print" not in source.text:
                raise RuntimeError("第一轮没有写出可查看的 wordcount.py")

            client.post(
                f"/api/sessions/{coding['id']}/messages",
                json={"content": "请继续修改 wordcount.py：忽略标点，并把同一个单词的大小写合并后再计数。"},
            )
            second = wait_idle(client, coding["id"])
            revised = client.get(
                f"/api/sessions/{coding['id']}/files/content", params={"path": "wordcount.py"}
            ).text
            if "lower" not in revised:
                raise RuntimeError("修改意见没有体现在 wordcount.py 里")

            notes = client.post("/api/sessions", json={"title": "材料整理"}).json()
            for name in ("会议记录.txt", "需求摘录.md"):
                client.post(
                    f"/api/sessions/{notes['id']}/files",
                    files={"file": (name, (MATERIALS / name).read_bytes(), "text/plain; charset=utf-8")},
                )
            client.post(
                f"/api/sessions/{notes['id']}/messages",
                json={"content": "请分析工作区里上传的材料，整理成 纪要报告.md。报告必须保留原文中的“接口下周冻结”。"},
            )
            report_state = wait_idle(client, notes["id"])
            report = client.get(
                f"/api/sessions/{notes['id']}/files/content", params={"path": "纪要报告.md"}
            )
            if report.status_code != 200 or "接口下周冻结" not in report.text:
                raise RuntimeError("纪要报告没有保留原文")
            if "\ufffd" in report.text or "\ufffd" in revised:
                raise RuntimeError("结果里出现了乱码")

            again = client.get(f"/api/sessions/{coding['id']}").json()
            sessions = client.get("/api/sessions").json()["sessions"]
            if {item["id"] for item in sessions} < {coding["id"], notes["id"]}:
                raise RuntimeError("关闭请求后找不到原来的会话")
            if not any(message["role"] == "assistant" for message in again["messages"]):
                raise RuntimeError("代码会话的历史没有保留")

        result = {
            "health": {
                "agentMode": health.get("agentMode"),
                "model": health.get("model"),
                "agentBinFound": health.get("agentBinFound"),
            },
            "codingSession": coding["id"],
            "notesSession": notes["id"],
            "revisedHasLower": "lower" in revised,
            "reportKeepsSource": "接口下周冻结" in report.text,
            "sessions": [item["title"] for item in sessions],
            "codingReply": [message["content"][:400] for message in second["messages"] if message["role"] == "assistant"],
            "reportReply": [message["content"][:400] for message in report_state["messages"] if message["role"] == "assistant"],
        }
        (EVIDENCE / "live-scenario.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("scenario-ok")
    finally:
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        log_handle.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"scenario-failed: {exc}", file=sys.stderr)
        raise
