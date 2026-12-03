"""Turn non-streaming model responses into one SSE event.

Some exam gateways close a long streaming response. OpenCode expects a stream,
so this local relay reads a complete reply and hands it back as SSE.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config

_lock = threading.Lock()
_port: int | None = None


def _chunks(payload: dict) -> tuple[dict, dict]:
    choice = (payload.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    tools = message.get("tool_calls") or []
    delta: dict = {"role": message.get("role") or "assistant"}
    if isinstance(message.get("content"), str) and message.get("content"):
        delta["content"] = message["content"]
    if tools:
        delta["tool_calls"] = []
        for index, call in enumerate(tools):
            function = call.get("function") or {}
            delta["tool_calls"].append(
                {
                    "index": index,
                    "id": call.get("id"),
                    "type": call.get("type") or "function",
                    "function": {
                        "name": function.get("name") or "",
                        "arguments": function.get("arguments") or "",
                    },
                }
            )
    shared = {
        "id": payload.get("id") or "relay",
        "object": "chat.completion.chunk",
        "created": payload.get("created") or 0,
        "model": payload.get("model"),
    }
    first = {
        **shared,
        "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
    }
    finish = choice.get("finish_reason") or ("tool_calls" if tools else "stop")
    second = {
        **shared,
        "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
    }
    return first, second


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        return

    def do_GET(self) -> None:
        self._forward(b"")

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or "0")
        self._forward(self.rfile.read(length) if length else b"")

    def _forward(self, raw: bytes) -> None:
        upstream = config.agent_base_url().rstrip("/")
        path = self.path
        if path.startswith("/v1"):
            path = path[3:]
        target = upstream + path
        want_stream = False
        if raw and path.rstrip("/").endswith("/chat/completions"):
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                body = None
            if isinstance(body, dict) and body.get("stream"):
                want_stream = True
                body["stream"] = False
                raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(target, data=raw or None, method=self.command)
        request.add_header("Content-Type", "application/json")
        authorization = self.headers.get("Authorization")
        if authorization:
            request.add_header("Authorization", authorization)
        elif config.agent_api_key():
            request.add_header("Authorization", f"Bearer {config.agent_api_key()}")
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                status = response.status
                payload = response.read()
                content_type = response.headers.get("Content-Type") or "application/json"
        except urllib.error.HTTPError as exc:
            status = exc.code
            payload = exc.read()
            content_type = exc.headers.get("Content-Type") or "application/json"
            want_stream = False
        except urllib.error.URLError as exc:
            message = json.dumps({"error": {"message": str(exc.reason)}}, ensure_ascii=False).encode("utf-8")
            self._send(502, "application/json; charset=utf-8", message)
            return
        if want_stream and status == 200:
            try:
                parsed = json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send(status, content_type, payload)
                return
            first, second = _chunks(parsed)
            lines = [
                f"data: {json.dumps(first, ensure_ascii=False)}\n\n",
                f"data: {json.dumps(second, ensure_ascii=False)}\n\n",
                "data: [DONE]\n\n",
            ]
            self._send(200, "text/event-stream; charset=utf-8", "".join(lines).encode("utf-8"))
            return
        self._send(status, content_type, payload)

    def _send(self, status: int, content_type: str, payload: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def ensure() -> str:
    global _port
    with _lock:
        if _port is not None:
            return f"http://127.0.0.1:{_port}/v1"
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        _port = int(server.server_address[1])
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{_port}/v1"
