"""Compress older turns before they are sent to the agent."""

from __future__ import annotations


def _one_line(text: str, limit: int) -> str:
    line = " ".join(text.split())
    if len(line) <= limit:
        return line
    return line[: limit - 1] + "…"


def compress_history(
    messages: list[dict],
    recent_budget: int = 2400,
    recent_turns: int = 6,
    summary_limit: int = 8,
) -> str:
    """Keep the latest turns and replace older ones with one line each."""
    if not messages:
        return "（这是本会话的第一轮）"
    recent: list[str] = []
    older: list[dict] = []
    used = 0
    for message in reversed(messages):
        text = str(message.get("content") or "").strip()
        if not text:
            continue
        room = min(400, recent_budget - used)
        if len(recent) < recent_turns and room >= 40:
            clip = text[:room]
            recent.append(f"{message.get('role') or 'user'}: {clip}")
            used += len(clip)
        else:
            older.append(message)
    recent.reverse()
    older.reverse()
    parts: list[str] = []
    if older:
        lines = [
            f"- {message.get('role') or 'user'}: {_one_line(str(message.get('content') or ''), 80)}"
            for message in older[-summary_limit:]
        ]
        parts.append("更早的对话已压缩：\n" + "\n".join(lines))
    if recent:
        parts.append("最近的对话：\n" + "\n".join(recent))
    return "\n\n".join(parts) if parts else "（这是本会话的第一轮）"


def fold_stream(parts: list[str]) -> str:
    """Join model chunks without repeating a snapshot that already contains them."""
    current = ""
    for part in parts:
        piece = part.replace("\x00", "").replace("\ufffd", "")
        if not piece.strip():
            continue
        if not current:
            current = piece
            continue
        if piece.startswith(current):
            current = piece
            continue
        if current.startswith(piece):
            continue
        overlap = 0
        for size in range(min(len(current), len(piece)), 7, -1):
            if current.endswith(piece[:size]):
                overlap = size
                break
        if overlap:
            current += piece[overlap:]
            continue
        if piece in current:
            continue
        current += piece
    return current.strip()


def build_task_prompt(
    user_text: str,
    history: list[dict],
    files: list[str],
    resumed: bool,
) -> str:
    listing = "\n".join(f"- {name}" for name in files) or "- （工作区还没有文件）"
    if resumed:
        context = compress_history(history, recent_budget=800, recent_turns=2, summary_limit=4)
        follow = "这是同一会话的后续请求。请在已有文件上继续，不要另起一项无关工作。\n"
    else:
        context = compress_history(history, recent_budget=2400, recent_turns=6, summary_limit=8)
        follow = ""
    prompt = (
        "你是云端工作台中的执行助手。请用 UTF-8 中文回答。\n"
        "当前目录就是这次会话的工作区。请直接完成请求，把结果写成 UTF-8 文件。\n"
        "不要追问确认。完成后用简短中文说明改了哪些文件。\n"
        f"{follow}\n"
        f"工作区现有文件：\n{listing}\n\n"
        f"{context}\n\n"
        f"用户本轮请求：\n{user_text.strip()}\n"
    )
    return prompt[:9000]
