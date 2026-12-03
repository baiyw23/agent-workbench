"""Run OpenCode (or the local stand-in) inside a session workspace and record what happens."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import config, context, db, model_agent, opencode_config, relay, workspace

_guard = threading.Lock()
_running: set[str] = set()
_procs: dict[str, subprocess.Popen] = {}
_cancelled: set[str] = set()


class BusyError(RuntimeError):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_running(session_id: str) -> bool:
    with _guard:
        return session_id in _running


def _script_command(folder: Path, prompt: str) -> list[str]:
    prompt_dir = config.data_dir() / "prompts"
    prompt_dir.mkdir(parents=True, exist_ok=True)
    prompt_path = prompt_dir / f"{folder.name}.txt"
    prompt_path.write_text(prompt, encoding="utf-8")
    script = config.ROOT / "scripts" / "fake_agent.py"
    return [
        sys.executable,
        str(script),
        "--workspace",
        str(folder),
        "--prompt-file",
        str(prompt_path),
    ]


def _compose_prompt(session_id: str, user_text: str) -> str:
    files = [item["path"] for item in workspace.list_files(session_id)]
    history = db.list_messages(session_id)[:-1]
    session = db.get_session(session_id) or {}
    resumed = bool(session.get("agent_session_id"))
    return context.build_task_prompt(user_text, history, files, resumed)


def _parse_line(line: str) -> dict:
    text = line.strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {"kind": "log", "text": text[:2000]}
    if not isinstance(data, dict):
        return {"kind": "log", "text": text[:2000]}
    session_key = str(data.get("sessionID") or data.get("sessionId") or "")
    kind_name = str(data.get("type") or "").lower()
    body = data.get("text") or data.get("content") or ""
    part = data.get("part")
    if isinstance(part, dict) and not body:
        body = part.get("text") or part.get("content") or ""
    if not isinstance(body, str):
        body = json.dumps(data, ensure_ascii=False)
    if kind_name in {"session", "session.created"}:
        return {"kind": "session", "text": session_key, "sessionID": session_key}
    if any(token in kind_name for token in ("think", "reason")) and body:
        return {"kind": "thought", "text": body[:4000], "sessionID": session_key}
    if "tool" in kind_name:
        detail = data.get("name") or data.get("tool") or body or kind_name
        return {"kind": "tool", "text": str(detail)[:2000], "sessionID": session_key}
    if any(token in kind_name for token in ("text", "assistant", "delta", "message")) and body:
        return {"kind": "assistant_delta", "text": body[:4000], "sessionID": session_key}
    if session_key and not kind_name:
        return {"kind": "session", "text": session_key, "sessionID": session_key}
    return {"kind": "log", "text": text[:2000], "sessionID": session_key}


def _kill(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            proc.terminate()
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        proc.kill()


def cancel(session_id: str) -> bool:
    with _guard:
        if session_id not in _running:
            return False
        _cancelled.add(session_id)
        proc = _procs.get(session_id)
    if proc is not None:
        _kill(proc)
    return True


def _utf8_env(base: dict | None = None) -> dict:
    env = os.environ.copy() if base is None else dict(base)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["LANG"] = "C.UTF-8"
    env["LC_ALL"] = "C.UTF-8"
    return env


def _decode_chunk(raw: bytes) -> str:
    if not raw:
        return ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gbk", errors="replace")


def _child_env(config_path: Path) -> dict:
    env = _utf8_env()
    env["OPENCODE_CONFIG"] = str(config_path)
    env["OPENCODE_CONFIG_CONTENT"] = config_path.read_text(encoding="utf-8")
    env["OPENCODE_DISABLE_FREE_MODELS"] = "1"
    home = config.data_dir() / "home"
    xdg = config.data_dir() / "xdg"
    env["HOME"] = str(home)
    env["XDG_CONFIG_HOME"] = str(xdg)
    if config.agent_api_key():
        env["AGENT_API_KEY"] = config.agent_api_key()
    return env


def _prepare_command(session_id: str, folder: Path, prompt: str) -> tuple[list[str], dict]:
    mode = config.agent_mode()
    if mode == "script":
        return _script_command(folder, prompt), _utf8_env()
    if not config.agent_api_key() or not config.agent_base_url():
        raise RuntimeError("未配置 AGENT_API_KEY 或 AGENT_BASE_URL，无法启动 OpenCode。")
    binary = config.agent_bin()
    if shutil.which(binary) is None and not Path(binary).exists():
        raise RuntimeError(f"找不到 Agent CLI：{binary}")
    config_path = opencode_config.write(config.data_dir(), relay.ensure())
    session = db.get_session(session_id) or {}
    cmd = opencode_config.command(
        binary, str(folder), prompt, session.get("agent_session_id")
    )
    return cmd, _child_env(config_path)


def _execute(session_id: str, run_id: int, folder: Path, prompt: str) -> None:
    collected: list[str] = []
    exit_code: Optional[int] = None
    error: Optional[str] = None
    timed_out = False
    try:
        try:
            cmd, env = _prepare_command(session_id, folder, prompt)
        except RuntimeError as exc:
            error = str(exc)
            db.add_event(run_id, session_id, "status", error, now())
            db.add_message(session_id, "assistant", f"这次执行没有完成：{error}", now())
            db.finish_run(run_id, "failed", now(), None, error)
            db.set_agent_session(session_id, None)
            db.touch(session_id, now(), status="failed")
            return

        db.add_event(run_id, session_id, "status", "已开始执行", now())
        popen_kwargs = {
            "cwd": str(folder),
            "env": env,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **popen_kwargs)
        with _guard:
            _procs[session_id] = proc
            already_cancelled = session_id in _cancelled
        if already_cancelled:
            _kill(proc)

        def _timeout() -> None:
            nonlocal timed_out
            if proc.poll() is None:
                timed_out = True
                _cancelled.add(session_id)
                _kill(proc)

        timer = threading.Timer(config.timeout_sec(), _timeout)
        timer.daemon = True
        timer.start()
        assert proc.stdout is not None
        for raw in proc.stdout:
            parsed = _parse_line(_decode_chunk(raw))
            if not parsed:
                continue
            agent_session = parsed.get("sessionID") or ""
            if agent_session:
                db.set_agent_session(session_id, str(agent_session))
            kind = parsed.get("kind")
            if kind == "assistant_delta":
                collected.append(parsed.get("text") or "")
            elif kind:
                db.add_event(run_id, session_id, kind, parsed.get("text") or "", now())
        exit_code = proc.wait()
        timer.cancel()
    except Exception as exc:  # noqa: BLE001 - surface any runner failure in the transcript
        error = f"执行器异常：{exc}"
    finally:
        with _guard:
            _procs.pop(session_id, None)
            cancelled = session_id in _cancelled
            _cancelled.discard(session_id)
            _running.discard(session_id)

    if error is None and timed_out:
        error = "运行超过时限，已终止"
    if error is None and cancelled:
        error = "运行已取消"
    if error is None and exit_code not in (0, None):
        error = f"Agent CLI 退出码 {exit_code}"

    if error:
        status = "failed"
        if cancelled and not timed_out:
            status = "cancelled"
            db.touch(session_id, now(), status="idle")
        else:
            db.touch(session_id, now(), status="failed")
        db.add_event(run_id, session_id, "status", error, now())
        db.add_message(session_id, "assistant", f"这次执行没有完成：{error}", now())
        db.set_agent_session(session_id, None)
        db.finish_run(run_id, "cancelled" if status == "cancelled" else "failed", now(), exit_code, error)
        return

    answer = context.fold_stream(collected)
    if not answer:
        answer = "已完成。请在右侧查看工作区里的成果文件。"
    db.add_message(session_id, "assistant", answer[:20000], now())
    db.add_event(run_id, session_id, "status", "执行结束", now())
    db.finish_run(run_id, "succeeded", now(), exit_code, None)
    db.touch(session_id, now(), status="idle")


def _execute_model(session_id: str, run_id: int, user_text: str) -> None:
    try:
        answer = model_agent.run(
            session_id,
            user_text,
            lambda text: db.add_event(run_id, session_id, "thought", text, now()),
        )
        db.add_message(session_id, "assistant", answer[:20000], now())
        db.add_event(run_id, session_id, "thought", "这项工作已经完成。", now())
        db.finish_run(run_id, "succeeded", now(), 0, None)
        db.touch(session_id, now(), status="idle")
    except Exception as exc:  # noqa: BLE001 - show the failure in the transcript
        message = str(exc).replace("\ufffd", "") or "执行失败"
        db.add_event(run_id, session_id, "thought", message, now())
        db.add_message(session_id, "assistant", f"这次执行没有完成：{message}", now())
        db.finish_run(run_id, "failed", now(), None, message)
        db.touch(session_id, now(), status="failed")
    finally:
        with _guard:
            _running.discard(session_id)


def start(session_id: str, user_text: str) -> int:
    folder = workspace.ensure(session_id)
    with _guard:
        if session_id in _running:
            raise BusyError("这个会话正在执行")
        _running.add(session_id)
        run_id = db.create_run(session_id, now())
        db.touch(session_id, now(), status="running")
    if config.agent_mode() == "model":
        target = _execute_model
        args = (session_id, run_id, user_text)
    else:
        target = _execute
        args = (session_id, run_id, folder, _compose_prompt(session_id, user_text))
    threading.Thread(target=target, args=args, daemon=True).start()
    return run_id
