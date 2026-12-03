"""Send one short task through the real OpenCode runner and save a secret-free result."""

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
DATA = ROOT / "demo" / "live"
EVIDENCE = ROOT / "demo" / "evidence"
BINARY = ROOT / ".tools" / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def main() -> None:
    if not BINARY.exists():
        raise RuntimeError(f"找不到 OpenCode：{BINARY}")
    DATA.mkdir(parents=True, exist_ok=True)
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["AGENT_MODE"] = "opencode"
    env["AGENT_BIN"] = str(BINARY)
    env["WORKBENCH_DATA"] = str(DATA)
    env["AGENT_TIMEOUT_SEC"] = "180"
    env["AGENT_APPROVE_FLAG"] = "--auto"
    env["PYTHONIOENCODING"] = "utf-8"
    port = free_port()
    log_path = EVIDENCE / "live-server.log"
    log_handle = log_path.open("w", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.app:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT),
        env=env,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
    )
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=20, trust_env=False) as client:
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
            if health is None:
                raise RuntimeError("真实模式的工作台没有启动")
            if not health.get("apiKeyConfigured") or not health.get("baseUrlConfigured"):
                raise RuntimeError("真实模式缺少接口配置")
            login = client.post(
                "/api/auth/login",
                json={
                    "username": env.get("WORKBENCH_TEST_USER", "tester"),
                    "password": env.get("WORKBENCH_TEST_PASSWORD", "tester123"),
                },
            )
            login.raise_for_status()
            created = client.post("/api/sessions", json={"title": "真实 CLI 联调"}).json()
            client.post(
                f"/api/sessions/{created['id']}/messages",
                json={"content": "请在当前目录创建 hello.txt，文件内容只能是一行 workbench-live-ok，不要写别的内容。"},
            )
            payload = None
            for _ in range(90):
                payload = client.get(f"/api/sessions/{created['id']}").json()
                if payload["session"]["status"] != "running":
                    break
                time.sleep(2)
            else:
                raise RuntimeError("真实 CLI 在三分钟内没有结束")
        hello = DATA / "workspaces" / created["id"] / "hello.txt"
        text = hello.read_text(encoding="utf-8") if hello.exists() else ""
        public_health = {
            "agentMode": health.get("agentMode"),
            "agentBinFound": health.get("agentBinFound"),
            "model": health.get("model"),
            "wire": health.get("wire"),
            "apiKeyConfigured": health.get("apiKeyConfigured"),
            "baseUrlConfigured": health.get("baseUrlConfigured"),
        }
        result = {
            "health": public_health,
            "status": payload["session"]["status"],
            "assistant": [message["content"][:1000] for message in payload["messages"] if message["role"] == "assistant"],
            "files": [item["path"] for item in payload["files"]],
            "hello": text.strip(),
        }
        (EVIDENCE / "live-result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if "workbench-live-ok" not in text:
            raise RuntimeError("OpenCode 没有写成预期文件。详情见 demo/evidence/live-result.json")
        print("live-ok")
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
        print(f"live-failed: {exc}", file=sys.stderr)
        raise
