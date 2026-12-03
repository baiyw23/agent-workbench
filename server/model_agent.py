"""Complete a workspace task with the configured chat model and write the files it returns."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from . import config, context, db, workspace

TEXT_SUFFIXES = {".py", ".md", ".txt", ".json", ".csv", ".toml", ".yml", ".yaml", ".html", ".css", ".js"}
FILE_BLOCK = re.compile(r"文件[:：]\s*([^\n`]+)\n+```[^\n]*\n(.*?)```", re.S)
CODE_FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.S)
NAMED_FILE = re.compile(r"[\w.\-]+\.(?:py|md|txt|json|csv)")

Emit = Callable[[str], None]


def extract_files(reply: str, user_text: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for match in FILE_BLOCK.finditer(reply):
        name = Path(match.group(1).strip().strip("`").strip()).name
        if name and not name.startswith("."):
            found.append((name, match.group(2).strip("\n") + "\n"))
    if found:
        return found
    fences = CODE_FENCE.findall(reply)
    names = NAMED_FILE.findall(user_text)
    if len(fences) == 1 and len(names) == 1:
        found.append((Path(names[0]).name, fences[0].strip("\n") + "\n"))
    return found


def _read_workspace(session_id: str) -> str:
    chunks: list[str] = []
    total = 0
    for item in workspace.list_files(session_id):
        path = workspace.resolve(session_id, item["path"])
        if path.suffix.lower() not in TEXT_SUFFIXES or item["size"] > 100_000:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")[:6000].replace("\ufffd", "")
        chunks.append(f"文件 {item['path']} 的当前内容：\n{text}")
        total += len(text)
        if total > 20000:
            break
    return "\n\n".join(chunks)


def _complete(prompt: str) -> str:
    if not config.agent_api_key() or not config.agent_base_url():
        raise RuntimeError("未配置 AGENT_API_KEY 或 AGENT_BASE_URL。")
    url = config.agent_base_url().rstrip("/") + "/chat/completions"
    body = json.dumps(
        {
            "model": config.agent_model(),
            "stream": False,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "你是云端工作台里的执行助手。请用 UTF-8 中文回答。"
                        "需要创建或修改文件时，每个文件都按这个格式输出，可以连续输出多个："
                        "文件：相对路径\n```语言\n完整文件内容\n```"
                        "不要省略文件内容。最后用简短中文说明结果。"
                    ),
                },
                {"role": "user", "content": prompt},
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {config.agent_api_key()}",
            "Content-Type": "application/json; charset=utf-8",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"模型接口返回 {exc.code}：{detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"模型接口连接失败：{exc.reason}") from exc
    message = ((payload.get("choices") or [{}])[0].get("message") or {})
    content = message.get("content") or ""
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part) for part in content
        )
    return str(content).replace("\x00", "").replace("\ufffd", "")


def run(session_id: str, user_text: str, emit: Emit) -> str:
    emit("正在整理这段会话里的上下文和已有文件。")
    history = db.list_messages(session_id)[:-1]
    names = [item["path"] for item in workspace.list_files(session_id)]
    prompt = context.build_task_prompt(user_text, history, names, resumed=len(history) > 0)
    existing = _read_workspace(session_id)
    if existing:
        prompt += "\n\n" + existing
    emit("正在调用模型完成这项工作。")
    reply = _complete(prompt[:14000])
    written = []
    for name, content in extract_files(reply, user_text):
        target = workspace.resolve(session_id, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        written.append(name)
        emit(f"已写入 {name}。")
    if not reply.strip():
        reply = "已完成。"
    if written and "文件：" not in reply and "文件:" not in reply:
        reply += "\n\n已写入：" + "、".join(written)
    return reply.strip()
