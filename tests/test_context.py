from server.context import build_task_prompt, compress_history, fold_stream
from server.model_agent import extract_files


def test_older_turns_are_compressed():
    messages = [
        {"role": "user", "content": "最早的要求：" + "甲" * 400},
        {"role": "assistant", "content": "最早的结果：" + "乙" * 400},
        {"role": "user", "content": "请把排序改成按字母序"},
        {"role": "assistant", "content": "已经改成按字母序"},
    ]
    text = compress_history(messages, recent_budget=200, recent_turns=2, summary_limit=4)
    assert "更早的对话已压缩" in text
    assert "甲" * 200 not in text
    assert "按字母序" in text


def test_stream_snapshots_do_not_repeat():
    folded = fold_stream(["你", "你好", "你好，世界", "你好，世界"])
    assert folded == "你好，世界"


def test_stream_tokens_are_joined():
    assert fold_stream(["词", "频"]) == "词频"


def test_follow_up_prompt_stays_short_and_keeps_the_request():
    history = [{"role": "user", "content": "旧对话" + "丙" * 3000}]
    prompt = build_task_prompt("请忽略标点", history, ["wordcount.py"], resumed=True)
    assert "请忽略标点" in prompt
    assert "wordcount.py" in prompt
    assert "后续请求" in prompt
    assert len(prompt) < 5000
    assert "丙" * 500 not in prompt
    assert "报告" not in prompt


def test_model_reply_becomes_workspace_files():
    reply = "文件：wordcount.py\n```python\nprint('ok')\n```\n\n已经写好。"
    files = extract_files(reply, "请开发词频工具")
    assert files == [("wordcount.py", "print('ok')\n")]
