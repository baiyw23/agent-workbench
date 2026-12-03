#!/usr/bin/env python3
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
        print(f"{word}\t{count}")


if __name__ == "__main__":
    main()
