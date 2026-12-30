# SPDX-License-Identifier: Apache-2.0
"""Logstashの出力を正解と照合する。

使い方: python3 check.py 出力ファイル answers/practice.jsonl --logs give_to_ai/logs [--again 2回目の出力] [--show-answer]
--logs を付けると、見出しに元のログをそのまま出す（付けないと伏せた後のログが出て、AIへのヒントになる）
--show-answer を付けると正解の値も表示する（人が確認するとき用。AIには渡さない）
"""
import argparse
import json
import re
import sys
from pathlib import Path

FIELDS = ["source", "event_time", "level", "host", "service", "message", "user", "src_ip", "order_id",
          "amount", "stack_trace", "likes", "tags", "parse_status", "raw"]
MAIL = re.compile(r"[\w.+*-]+@([\w-]+(?:\.[\w-]+)+)")


def read(path):
    rows, broken = [], 0
    if not Path(path).exists():
        return rows, broken
    for line in Path(path).read_text(encoding="utf-8").split("\n"):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                broken += 1
    return rows, broken


def key(row):
    """メールを伏せ忘れた行も対応付けられるよう、伏せた形にそろえて比べる。"""
    return MAIL.sub(r"***@\1", str(row.get("raw", ""))).strip()


def same(a, b):
    return type(a) is type(b) and a == b


def log_files(log_dir):
    """ログのファイルを名前順に返す。macOSの .DS_Store などの隠しファイルは除く。"""
    return sorted(p for p in Path(log_dir).iterdir() if not p.name.startswith("."))


def originals(log_dir):
    """伏せた後の1行目から、元のログの行を引けるようにする。

    見出しに伏せた後のログを出すと、「伏せるべき」というヒントになるため。
    """
    lines = [x for p in log_files(log_dir) for x in p.read_text(encoding="utf-8").split("\n") if x]
    return {MAIL.sub(r"***@\1", x): x for x in lines}


def compare(out_path, answer_path, again_path=None, log_dir=None):
    """(正解した件数, 全件数, 問題の一覧) を返す。問題は (見出し, 項目, 出力, 正解)。"""
    answers, _ = read(answer_path)
    outputs, broken = read(out_path)
    issues, by_key = [], {}
    if broken:
        issues.append(("出力全体", "JSONとして読めない行", broken, 0))
    for row in outputs:
        by_key.setdefault(key(row), []).append(row)
    second = {key(r): r.get("event_id") for r in read(again_path)[0]} if again_path else None

    source_lines = originals(log_dir) if log_dir else {}
    correct, seen_ids = 0, {}
    for answer in answers:
        first = answer["raw"].splitlines()[0]
        name = f"[{answer['source']}] {source_lines.get(first, first)[:70]}"
        found = by_key.pop(key(answer), [])
        if len(found) != 1:
            issues.append((name, "出力された件数", len(found), 1))
            continue
        row, before = found[0], len(issues)
        for field in FIELDS:
            got, want = row.get(field), answer.get(field)
            if not same(got, want):
                issues.append((name, field, got, want))
        event_id = row.get("event_id")
        if not isinstance(event_id, str) or not event_id:
            issues.append((name, "event_id", event_id, "空でない文字列"))
        elif event_id in seen_ids:
            issues.append((name, "event_id", "別のログと同じ値", "ログごとに違う値"))
        elif second is not None and second.get(key(answer)) != event_id:
            issues.append((name, "event_id", "2回目と違う値", "毎回同じ値"))
        seen_ids[event_id] = True
        correct += len(issues) == before
    for rows in by_key.values():
        for row in rows:
            issues.append((f"余分な出力: {str(row.get('raw'))[:70]!r}", "出力された件数", 1, 0))
    return correct, len(answers), issues


def report(result, show_answer=False):
    correct, total, issues = result
    lines = [f"正解: {correct} / {total} 件"]
    for name, field, got, want in issues:
        text = "（なし）" if got is None else json.dumps(got, ensure_ascii=False)
        lines.append(f"- {name}\n  - {field} が不一致。出力: {text}")
        if show_answer:
            lines.append(f"  - 正解: {'（なし）' if want is None else json.dumps(want, ensure_ascii=False)}")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output")
    parser.add_argument("answer")
    parser.add_argument("--again")
    parser.add_argument("--logs")
    parser.add_argument("--show-answer", action="store_true")
    a = parser.parse_args()
    result = compare(a.output, a.answer, a.again, a.logs)
    print(report(result, a.show_answer))
    sys.exit(0 if result[0] == result[1] and not result[2] else 1)
