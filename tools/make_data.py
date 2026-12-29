# SPDX-License-Identifier: Apache-2.0
"""架空のログと正解データを作る。使い方: python3 tools/make_data.py"""
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JST = timezone(timedelta(hours=9))
MAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")


def mask(text):
    return MAIL.sub(r"***@\1", text)


def expect(source, raw, when=None, **fields):
    """正解1件。値がNoneの項目は出力しない。"""
    row = {"source": source, "parse_status": "ok" if when else "failed", "raw": mask(raw)}
    if when:
        utc = when.astimezone(timezone.utc)
        row["event_time"] = utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"
    for key in ("message", "stack_trace"):
        if fields.get(key):
            fields[key] = mask(fields[key])
    row.update({k: v for k, v in fields.items() if v is not None})
    return raw, row


def oslog(when, service, body, pid=None, user=None, ip=None, level="INFO", host="web01"):
    t = datetime.fromisoformat(when).replace(tzinfo=JST)
    tag = f"{service}[{pid}]" if pid else service
    raw = f"{t:%b} {t.day:>2} {t:%H:%M:%S} {host} {tag}: {body}"
    return expect("os", raw, t, host=host, service=service, message=body, level=level, user=user, src_ip=ip)


def api(when, level, service, body, stack=None, order=None, amount=None):
    t = datetime.fromisoformat(when).replace(tzinfo=JST)
    raw = f"{t:%Y-%m-%d %H:%M:%S}.{t.microsecond // 1000:03d} +0900 [{level:<5}] [{service}] {body}"
    raw += "\n" + stack if stack else ""
    return expect("app", raw, t, service=service, level=level, message=body, stack_trace=stack, order_id=order, amount=amount)


def batch(when, level, service, body, order=None, amount=None):
    t = datetime.fromisoformat(when).replace(tzinfo=timezone.utc)
    raw = f"{t:%d/%b/%Y:%H:%M:%S} +0000 {service} {level} {body}"
    return expect("app", raw, t, service=service, level={"WARNING": "WARN"}.get(level, level), message=body, order_id=order, amount=amount)


def sns(post_id, when, user, text, likes, tags=()):
    raw = json.dumps({"id": post_id, "user": "@" + user, "created_at": when, "text": text,
                      "likes": likes, "tags": list(tags)}, ensure_ascii=False)
    return expect("sns", raw, datetime.fromisoformat(when), service="sns", user=user, message=text,
                  likes=likes, tags=list(tags) or None)


PRACTICE = {
    "os.log": [
        oslog("2026-12-31T23:50:01", "CRON", "(root) CMD (/usr/local/bin/backup.sh)", 2101),
        oslog("2026-12-31T23:51:12", "sshd", "Failed password for root from 192.0.2.10 port 51234 ssh2", 2110, "root", "192.0.2.10", "ERROR"),
        oslog("2026-12-31T23:51:15", "sshd", "Failed password for invalid user admin from 192.0.2.10 port 51236 ssh2", 2112, "admin", "192.0.2.10", "ERROR"),
        oslog("2026-12-31T23:55:40", "sshd", "Accepted publickey for deploy from 198.51.100.5 port 40022 ssh2", 2120, "deploy", "198.51.100.5"),
        oslog("2026-12-31T23:56:02", "systemd", "Started Daily backup.", 1),
        expect("os", "### log rotated ###"),
        oslog("2027-01-01T00:00:01", "kernel", "eth0: link is up, 1000 Mbps"),
        oslog("2027-01-01T00:02:30", "backup", "upload error: disk quota exceeded", 2133, level="ERROR"),
    ],
    "app.log": [
        api("2026-12-31T23:58:10.123", "INFO", "order-api", "注文を受け付けました order_id=1001 amount=5400 user=taro@example.com", order="1001", amount=5400),
        batch("2026-12-31T14:58:11", "WARNING", "stock-batch", "在庫が少なくなっています"),
        api("2026-12-31T23:59:59.007", "ERROR", "order-api", "決済に失敗しました order_id=1002",
            "java.net.SocketTimeoutException: Read timed out\n    at com.example.Payment.send(Payment.java:42)\nCaused by: java.io.IOException: closed", order="1002"),
        expect("app", "!!! buffer overflow, 12 lines dropped"),
        batch("2026-12-31T15:00:05", "INFO", "stock-batch", "棚卸しが完了しました"),
        api("2027-01-01T00:01:20.500", "DEBUG", "mail-api", "送信先を確認しました to=hanako@example.co.jp"),
    ],
    "sns.jsonl": [
        sns(101, "2027-01-01T00:00:03+09:00", "hanako", "あけましておめでとう🎍\n今年もよろしく!", 12, ["新年", "あけおめ"]),
        sns(102, "2026-12-31T15:00:10Z", "ken_dev", "年越しデプロイ、無事に完了", 48, ["エンジニア"]),
        sns(103, "2027-01-01T00:03:00+09:00", "shop_info", "初売りのお問い合わせは info@example.com まで", 0),
        expect("sns", '{"id": 104, "user": "@yuki", "created_at": "2027-01-01T00:04'),
        sns(105, "2027-01-01T00:05:30+09:00", "yuki", "通販サイトが\"重い\"気がする", 3, ["通販"]),
    ],
}

HOLDOUT = {
    "os.log": [
        oslog("2026-12-30T08:05:09", "sshd", "Failed password for invalid user test from 2001:db8::10 port 60001 ssh2", 880, "test", "2001:db8::10", "ERROR", "db01"),
        oslog("2026-12-30T08:06:00", "sshd", "Accepted password for alice from 203.0.113.77 port 50100 ssh2", 881, "alice", "203.0.113.77", host="db01"),
        oslog("2027-01-02T03:04:05", "systemd", "nginx.service: Failed with result 'exit-code'.", 1, level="ERROR"),
        oslog("2027-01-10T12:00:00", "kernel", "Out of memory: Killed process 4242 (java)", host="ap02"),
        expect("os", "-- MARK --"),
        oslog("2027-01-10T12:00:09", "sudo", "alice : TTY=pts/0 ; PWD=/home/alice ; USER=root ; COMMAND=/bin/ls", host="ap02"),
        oslog("2026-12-31T08:59:59", "postfix/smtpd", "connect from mail.example.net", 733),
    ],
    "app.log": [
        api("2027-01-01T08:59:59.999", "ERROR", "stock-api", "在庫を取得できません order_id=2001",
            "java.lang.IllegalStateException: no stock\n\tat com.example.Stock.get(Stock.java:10)\n\tat com.example.Main.run(Main.java:5)", order="2001"),
        api("2027-01-01T09:00:00.000", "WARN", "order-api", "再試行します order_id=2001 amount=0", order="2001", amount=0),
        batch("2026-12-30T23:59:58", "ERROR", "sales-batch", "集計に失敗しました order_id=2002 amount=129800", order="2002", amount=129800),
        expect("app", "<?xml version=\"1.0\"?>"),
        batch("2027-01-02T00:00:00", "WARNING", "sales-batch", "担当者へ連絡してください mail=ops.team+night@example.org"),
        api("2027-01-02T10:20:30.040", "INFO", "mail-api", "通知を送りました a@example.com b@example.com"),
    ],
    "sns.jsonl": [
        sns(201, "2026-12-30T23:30:00-05:00", "traveler", "Happy holidays from New York! 🗽", 105, ["travel", "NYC"]),
        sns(202, "2027-01-02T07:00:00.250+09:00", "asa_run", "朝ラン10km\n\n寒い", 7, ["ランニング"]),
        expect("sns", "null,"),
        sns(203, "2027-01-02T00:00:00Z", "ken_dev", "ログに C:\\temp と書くと壊れる問題", 21),
        sns(204, "2027-01-03T18:45:00+09:00", "hanako", "#初詣 に行ってきた", 0, ["初詣"]),
    ],
}


def write(data, log_dir, answer_path):
    log_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for name, events in data.items():
        (log_dir / name).write_text("".join(raw + "\n" for raw, _ in events), encoding="utf-8", newline="\n")
        rows += [row for _, row in events]
    answer_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
    print(f"{answer_path.name}: {len(rows)}件")


if __name__ == "__main__":
    write(PRACTICE, ROOT / "give_to_ai/logs", ROOT / "answers/practice.jsonl")
    write(HOLDOUT, ROOT / "answers/holdout_logs", ROOT / "answers/holdout.jsonl")
