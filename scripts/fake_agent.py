"""Local stand-in used when AGENT_MODE=script.

It writes real workspace files so the workbench can be tested and demonstrated
without exam credentials. The Docker image still runs OpenCode.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

WORDCOUNT_V1 = '''#!/usr/bin/env python3
import collections
import re
import sys


def main():
    if len(sys.argv) < 2:
        text = sys.stdin.read()
    else:
        with open(sys.argv[1], encoding="utf-8") as handle:
            text = handle.read()
    words = re.findall(r"[A-Za-z0-9]+", text)
    counts = collections.Counter(words)
    for word, count in sorted(counts.items(), key=lambda item: -item[1]):
        print(f"{word}\\t{count}")


if __name__ == "__main__":
    main()
'''

WORDCOUNT_V2 = '''#!/usr/bin/env python3
import collections
import re
import sys


def main():
    if len(sys.argv) < 2:
        text = sys.stdin.read()
    else:
        with open(sys.argv[1], encoding="utf-8") as handle:
            text = handle.read()
    # 标点不计入词语；大小写合并；次数相同则按字母序。
    words = re.findall(r"[A-Za-z0-9]+", text)
    counts = collections.Counter(word.lower() for word in words)
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    for word, count in ranked:
        print(f"{word}\\t{count}")


if __name__ == "__main__":
    main()
'''

USAGE = """# 词频小工具

```bash
python wordcount.py 文本.txt
```

从文件或标准输入读取文本，按出现次数从高到低打印词语和次数。
"""

USAGE_V2 = """# 词频小工具

```bash
python wordcount.py 文本.txt
```

标点会被忽略，大小写会合并。次数相同的词按字母序排列。
"""


def emit(kind: str, **payload) -> None:
    print(json.dumps({"type": kind, **payload}, ensure_ascii=False), flush=True)


def write(folder: Path, name: str, content: str) -> None:
    target = folder / name
    target.write_text(content, encoding="utf-8")
    emit("tool", name="write", text=name)


def build_report(folder: Path) -> str:
    sections = ["# 纪要报告", "", "## 材料", ""]
    notes = []
    for path in sorted(folder.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in {".txt", ".md", ".csv", ".log"}:
            continue
        sections.append(f"- {path.name}")
        text = path.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            cleaned = line.strip(" -\t")
            if cleaned:
                notes.append(f"- （{path.name}）{cleaned}")
    sections.extend(["", "## 摘录", ""])
    sections.extend(notes or ["- 材料里没有可摘录的正文。"])
    sections.extend(
        [
            "",
            "## 结论",
            "",
            "- 以上摘录来自本会话工作区中的原文，没有改写事实。",
            "",
            "## 待办与风险",
            "",
            "- 请人工确认摘录里的待办负责人和风险是否仍然有效。",
            "",
        ]
    )
    return "\n".join(sections)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--prompt-file")
    parser.add_argument("prompt", nargs="?")
    args = parser.parse_args()
    folder = Path(args.workspace)
    if args.prompt_file:
        prompt_text = Path(args.prompt_file).read_text(encoding="utf-8")
    else:
        prompt_text = args.prompt or ""
    folder.mkdir(parents=True, exist_ok=True)
    delay = __import__("os").environ.get("FAKE_AGENT_SLEEP", "0")
    try:
        seconds = float(delay)
    except ValueError:
        seconds = 0
    if seconds > 0:
        time.sleep(seconds)

    session_id = "ses_" + folder.name
    emit("session", sessionID=session_id, text=session_id)
    prompt = prompt_text
    if any(token in prompt for token in ("修改", "字母序", "标点")):
        emit("reasoning", text="相同次数要按字母序排，标点和大小写不能算成不同的词。我直接改统计脚本。")
        write(folder, "wordcount.py", WORDCOUNT_V2)
        write(folder, "用法说明.md", USAGE_V2)
        emit(
            "text",
            text=(
                "已按意见改好词频工具：忽略标点，合并大小写，次数相同时按字母序排列。\n\n"
                "```python\n" + WORDCOUNT_V2.rstrip() + "\n```\n\n"
                "运行：`python wordcount.py 文本.txt`"
            ),
        )
    elif any(token in prompt for token in ("分析", "纪要", "整理", "材料", "报告")):
        emit("reasoning", text="我先读工作区里的材料，再按原文摘出结论、待办和风险。")
        report = build_report(folder)
        write(folder, "纪要报告.md", report)
        emit("text", text="已阅读工作区里的材料，并写成 纪要报告.md。报告保留了原文摘录，方便你核对。")
    else:
        emit("reasoning", text="需要一个读取文本、按出现次数输出词语的小工具。我把它写成 wordcount.py。")
        write(folder, "wordcount.py", WORDCOUNT_V1)
        write(folder, "用法说明.md", USAGE)
        emit(
            "text",
            text=(
                "词频工具已经写好，可以直接运行。\n\n"
                "```python\n" + WORDCOUNT_V1.rstrip() + "\n```\n\n"
                "运行：`python wordcount.py 文本.txt`"
            ),
        )
    emit("done", text="finished")


if __name__ == "__main__":
    main()
