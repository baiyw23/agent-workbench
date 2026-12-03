"""Build OpenCode config from environment variables. The API key is referenced, not copied."""

from __future__ import annotations

import json
from pathlib import Path

from . import config


def provider_package() -> str:
    if config.agent_wire() == "responses":
        return "@opencode/ai/providers/openai-compatible/responses"
    return "@opencode/ai/providers/openai-compatible"


def build(base_url: str | None = None) -> dict:
    model = config.agent_model()
    endpoint = (base_url or config.agent_base_url()).strip()
    return {
        "$schema": "https://opencode.ai/config.json",
        "model": "exam/default",
        "providers": {
            "exam": {
                "name": "Exam",
                "env": ["AGENT_API_KEY"],
                "package": provider_package(),
                "settings": {
                    "baseURL": endpoint,
                    "apiKey": "{env:AGENT_API_KEY}",
                },
                "models": {
                    "default": {
                        "name": model,
                        "modelID": model,
                        "capabilities": {
                            "tools": True,
                            "input": ["text"],
                            "output": ["text"],
                        },
                        "limit": {
                            "context": config.context_limit(),
                            "output": 8192,
                        },
                    }
                },
            }
        },
        "permissions": [
            {"action": "read", "resource": "*", "effect": "allow"},
            {"action": "edit", "resource": "*", "effect": "allow"},
            {"action": "shell", "resource": "*", "effect": "allow"},
            {"action": "web", "resource": "*", "effect": "allow"},
            {"action": "external_directory", "resource": "*", "effect": "deny"},
        ],
    }


def write(directory: Path, base_url: str | None = None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(build(base_url), ensure_ascii=False, indent=2)
    targets = [
        directory / "opencode.json",
        directory / "home" / ".config" / "opencode" / "opencode.json",
        directory / "xdg" / "opencode" / "opencode.json",
    ]
    for target in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(payload, encoding="utf-8")
    return targets[0]


def command(binary: str, workspace: str, prompt: str, agent_session_id: str | None) -> list[str]:
    flag = config.approve_flag()
    cmd = [
        binary,
        "--standalone",
        "run",
        "--format",
        "json",
        "--model",
        "exam/default",
    ]
    if flag:
        cmd.append(flag)
    if agent_session_id:
        cmd.extend(["--session", agent_session_id])
    cmd.append(prompt)
    return cmd
