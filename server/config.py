"""Runtime settings. Secrets stay in the environment and are never written to the repo."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_dotenv() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_dotenv()


def data_dir() -> Path:
    return Path(os.environ.get("WORKBENCH_DATA", str(ROOT / "data"))).resolve()


def agent_mode() -> str:
    return os.environ.get("AGENT_MODE", "opencode").strip().lower()


def agent_bin() -> str:
    configured = os.environ.get("AGENT_BIN", "opencode").strip() or "opencode"
    if shutil.which(configured) or Path(configured).exists():
        return configured
    bundled = ROOT / ".tools" / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe"
    if bundled.exists():
        return str(bundled)
    return configured


def agent_model() -> str:
    return os.environ.get("AGENT_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"


def agent_base_url() -> str:
    return os.environ.get("AGENT_BASE_URL", "").strip()


def agent_api_key() -> str:
    return os.environ.get("AGENT_API_KEY", "").strip()


def agent_wire() -> str:
    wire = os.environ.get("AGENT_WIRE", "chat").strip().lower()
    return wire if wire in {"chat", "responses"} else "chat"


def approve_flag() -> str:
    return os.environ.get("AGENT_APPROVE_FLAG", "--auto").strip()


def timeout_sec() -> int:
    raw = os.environ.get("AGENT_TIMEOUT_SEC", "600")
    try:
        value = int(raw)
    except ValueError:
        return 600
    return value if value > 0 else 600


def context_limit() -> int:
    raw = os.environ.get("AGENT_CONTEXT_LIMIT", "128000")
    try:
        value = int(raw)
    except ValueError:
        return 128000
    return value if value > 0 else 128000
