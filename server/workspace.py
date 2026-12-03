"""Per-session directories. Every path is checked so it stays inside the workspace."""

from __future__ import annotations

import shutil
from pathlib import Path

from . import config

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_LISTED_FILES = 500


def root() -> Path:
    path = config.data_dir() / "workspaces"
    path.mkdir(parents=True, exist_ok=True)
    return path


def ensure(session_id: str) -> Path:
    path = root() / session_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def remove(session_id: str) -> None:
    path = root() / session_id
    if path.exists():
        shutil.rmtree(path)


def resolve(session_id: str, relative: str) -> Path:
    if relative is None or relative.strip() == "":
        raise ValueError("缺少文件路径")
    raw = relative.replace("\\", "/").strip()
    if raw.startswith("/") or raw.startswith("~"):
        raise ValueError("路径不允许越出工作区")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise ValueError("路径不允许越出工作区")
    base = ensure(session_id).resolve()
    target = base.joinpath(*parts).resolve()
    if target != base and base not in target.parents:
        raise ValueError("路径不允许越出工作区")
    return target


def list_files(session_id: str) -> list[dict]:
    base = ensure(session_id).resolve()
    found = []
    for path in base.rglob("*"):
        if not path.is_file():
            continue
        if any(part.startswith(".") for part in path.relative_to(base).parts):
            continue
        resolved = path.resolve()
        if base not in resolved.parents:
            continue
        stat = path.stat()
        found.append(
            {
                "path": path.relative_to(base).as_posix(),
                "size": stat.st_size,
                "modified": int(stat.st_mtime),
            }
        )
        if len(found) >= MAX_LISTED_FILES:
            break
    found.sort(key=lambda item: item["path"])
    return found
