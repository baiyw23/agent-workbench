"""Run the two exam scenarios against a local workbench and save the evidence."""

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
DATA = ROOT / "demo" / "run"
EVIDENCE = ROOT / "demo" / "evidence"
MATERIALS = ROOT / "demo" / "materials"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_ready(client: httpx.Client, process: subprocess.Popen, log_path: Path) -> dict:
    last_error = "服务没有输出"
    for _ in range(40):
        if process.poll() is not None:
            detail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
            raise RuntimeError(f"工作台进程已退出：\n{detail}")
        try:
            response = client.get("/api/health")
            if response.status_code == 200:
                return response.json()
            last_error = f"HTTP {response.status_code}"
        except httpx.HTTPError as exc:
            last_error = str(exc)
        time.sleep(0.25)
    detail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:] if log_path.exists() else ""
    raise RuntimeError(f"工作台没有启动：{last_error}\n{detail}")


def wait_idle(client: httpx.Client, session_id: str) -> dict:
    for _ in range(80):
        payload = client.get(f"/api/sessions/{session_id}").json()
        if payload["session"]["status"] != "running":
            return payload
        time.sleep(0.1)
    raise RuntimeError("会话没有在预期时间内结束")


def main() -> None:
    data = DATA / time.strftime("%H%M%S")
    data.mkdir(parents=True, exist_ok=True)
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["AGENT_MODE"] = "script"
    env["WORKBENCH_DATA"] = str(data)
    env["AGENT_TIMEOUT_SEC"] = "60"
    env.pop("AGENT_API_KEY", None)
    env["PYTHONIOENCODING"] = "utf-8"
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env.pop(key, None)
    env["NO_PROXY"] = "127.0.0.1,localhost"
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    log_path = EVIDENCE / "server.log"
    log_handle = log_path.open("w", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.app:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT),
        env=env,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
    )
    try:
        with httpx.Client(base_url=base, timeout=10, trust_env=False) as client:
            health = wait_ready(client, process, log_path)
            login = client.post(
                "/api/auth/login",
                json={
                    "username": env.get("WORKBENCH_TEST_USER", "tester"),
                    "password": env.get("WORKBENCH_TEST_PASSWORD", "tester123"),
                },
            )
            login.raise_for_status()
            coding = client.post("/api/sessions", json={"title": "未命名会话"}).json()
            client.post(
                f"/api/sessions/{coding['id']}/messages",
                json={"content": "请开发一个词频小工具，写成 wordcount.py，并写一份用法说明。它读取文本文件，统计每个词出现的次数，按次数从高到低输出。"},
            )
            first = wait_idle(client, coding["id"])
            sample = data / "workspaces" / coding["id"] / "sample.txt"
            sample.write_text("Apple, apple! banana banana\n", encoding="utf-8")
            before = subprocess.check_output(
                [sys.executable, "wordcount.py", "sample.txt"],
                cwd=str(sample.parent),
                text=True,
                encoding="utf-8",
            )
            client.post(
                f"/api/sessions/{coding['id']}/messages",
                json={"content": "请修改这个工具：忽略标点，合并大小写，次数相同时按字母序排列。"},
            )
            second = wait_idle(client, coding["id"])
            after = subprocess.check_output(
                [sys.executable, "wordcount.py", "sample.txt"],
                cwd=str(sample.parent),
                text=True,
                encoding="utf-8",
            )
            notes = client.post("/api/sessions", json={"title": "材料整理"}).json()
            for name in ("会议记录.txt", "需求摘录.md"):
                path = MATERIALS / name
                client.post(
                    f"/api/sessions/{notes['id']}/files",
                    files={"file": (name, path.read_bytes(), "text/plain")},
                )
            client.post(
                f"/api/sessions/{notes['id']}/messages",
                json={"content": "请分析这些材料，整理一份纪要报告，写入纪要报告.md。"},
            )
            report_state = wait_idle(client, notes["id"])
            report = client.get(
                f"/api/sessions/{notes['id']}/files/content",
                params={"path": "纪要报告.md"},
            ).text
            sessions = client.get("/api/sessions").json()["sessions"]
        (EVIDENCE / "修改前输出.txt").write_text(before, encoding="utf-8")
        (EVIDENCE / "修改后输出.txt").write_text(after, encoding="utf-8")
        (EVIDENCE / "纪要报告.md").write_text(report, encoding="utf-8")
        (EVIDENCE / "wordcount.py").write_text(
            (data / "workspaces" / coding["id"] / "wordcount.py").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        summary = {
            "health": health,
            "sessions": [
                {"id": item["id"], "title": item["title"], "status": item["status"]}
                for item in sessions
            ],
            "codingFiles": [item["path"] for item in second["files"]],
            "reportFiles": [item["path"] for item in report_state["files"]],
            "wordcountBefore": before,
            "wordcountAfter": after,
            "assistantCoding": [message["content"] for message in second["messages"] if message["role"] == "assistant"],
            "assistantReport": [message["content"] for message in report_state["messages"] if message["role"] == "assistant"],
        }
        (EVIDENCE / "result.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        (EVIDENCE / "演示记录.md").write_text(
            "\n".join(
                [
                    "# 演示记录",
                    "",
                    "这次记录由 `python scripts/demo.py` 在本机生成。这一轮强制使用 `AGENT_MODE=script`，用来稳定演示会话、续写、多会话和文件结果。",
                    "脚本走的是同一套接口。`.env` 配好后，默认的 `AGENT_MODE=opencode` 会改调 OpenCode CLI。",
                    "",
                    "## 代码任务",
                    "",
                    f"- 会话 `{coding['id']}` 先写出词频工具，再按“忽略标点、合并大小写、次数相同按字母序”继续修改。",
                    "- 修改前输出：",
                    "",
                    "```",
                    before.rstrip(),
                    "```",
                    "",
                    "- 修改后输出：",
                    "",
                    "```",
                    after.rstrip(),
                    "```",
                    "",
                    "## 材料任务",
                    "",
                    f"- 会话 `{notes['id']}` 上传了会议记录和需求摘录，助手写成了纪要报告。",
                    "- 两个会话同时留在列表里，关闭页面后仍可从服务端读回。",
                    "",
                    "## 会话列表",
                    "",
                    "```json",
                    json.dumps(summary["sessions"], ensure_ascii=False, indent=2),
                    "```",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        if "apple\t2" not in after.replace(" ", ""):
            raise RuntimeError("修改后的词频结果不符合预期")
        if "接口下周冻结" not in report:
            raise RuntimeError("纪要报告没有保留原文")
        if len(sessions) < 2:
            raise RuntimeError("多会话没有保留")
        print("demo-ok")
        print(f"evidence={EVIDENCE}")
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
        print(f"demo-failed: {exc}", file=sys.stderr)
        raise
