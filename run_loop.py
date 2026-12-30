# SPDX-License-Identifier: Apache-2.0
"""AIにLogstashの設定を作らせ、テスト結果を返して直させる。

使い方:
  python3 run_loop.py --model "モデル名" --runs 3
仕様書なし→仕様書ありの順に、1組ずつ --runs の回数だけ繰り返す。
モデル名は一覧の表示どおりに書ける（例: standard、"GPT-6.3 Astra"）。
一覧: perplexity computer models --efforts
途中で止まっても、同じコマンドで続きから再開する（終わった分は作り直さない）。
"""
import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from check import compare, log_files, report

ROOT = Path(__file__).resolve().parent
LOGS = ROOT / "give_to_ai/logs"
# 外部コマンドの実行や通信ができるプラグイン。見つけたら実行前に人が確認する
RISKY = re.compile(r"\b(exec|pipe|http|http_poller|tcp|udp|email|elasticsearch|s3|kafka)\s*\{")

# rubyは項目の加工によく使うので、次の処理を含むときだけ確認する
RISKY_RUBY = re.compile(r"\b(system|exec|spawn|fork|eval|instance_eval|class_eval|const_get|send|load|open|popen)\b\s*[\s(]"
                        r"|`|%x|\b(IO|File|FileUtils|Dir|Net|URI|Socket|TCPSocket|Open3|Kernel|Process|ENV|Java)\b"
                        r"|require\s+[\"'](?!(?:digest|json|time|date|openssl)\b)")
SUMMARY = ["条件", "組", "回", "構文", "練習用（19件中）", "本番用（18件中）", "消費クレジット", "AIの所要秒"]
CONDITIONS = {  # 条件: (記録に出す名前, AIに渡す説明ファイル)
    "no_spec": ("仕様書なし", "fields.md"),
    "rules_only": ("決めごと4行だけ", "rules.md"),
    "with_spec": ("仕様書あり", "spec.md"),
}
# 仕様書なしのAIが1回目に間違えた「決めごと」だけを、出力項目の一覧に足したもの
RULES = """
## 3. 決めごと

1. メールアドレスは、`@` より前を `***` に置き換える。`message`、`stack_trace`、`raw` のすべてに適用する。
2. os.logの `level` は、本文に `failed` か `error` を含めば `ERROR`、それ以外は `INFO` とする。大文字と小文字は区別しない。
3. 値がない項目は出力しない。空の `tags` と、SNSの `level` も出力しない。`0` は値として出力する。
4. SNSの `user` は、先頭の `@` を除く。
"""
LOG = None  # 記事に貼る記録の保存先。main で決める
# 既存のLogstashの設定に影響されないよう、検証専用の設定を使う
# jvm.options と log4j2.properties の項目は、Logstash（Apache License 2.0）の標準の設定にならっている
SETTINGS = {
    "logstash.yml": "api.enabled: false\n",
    "jvm.options": "-Xms1g\n-Xmx1g\n-Djava.awt.headless=true\n-Dfile.encoding=UTF-8\n",
    "log4j2.properties": """status = error
name = LogstashPropertiesConfig
appender.console.type = Console
appender.console.name = plain_console
appender.console.layout.type = PatternLayout
appender.console.layout.pattern = [%d{ISO8601}][%-5p][%-25c] %m%n
rootLogger.level = ${sys:ls.log.level}
rootLogger.appenderRef.console.ref = plain_console
""",
}


def say(text=""):
    """画面と記録用ファイルの両方に書く。"""
    progress("")
    print(text)
    if LOG:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(text + "\n")


def progress(text):
    """途中経過。画面の同じ行に出し、記録には残さない。"""
    print("\r\033[K" + text, end="", flush=True)


def ask_ai(prompt, work, condition, model, effort, session=None):
    """Perplexity CLIに依頼し、(設定, セッションID, 累計クレジット) を返す。"""
    cmd = [shutil.which("perplexity") or "perplexity", "computer", "exec", "--json", "--usage",
           "--timeout", "20m", "--on-interaction", "deny", "--output-last-message", str(work / "answer.md")]
    if session:
        cmd += ["--resume", session]
    else:
        # Cloudで動かし、必要なファイルだけを渡す。answers/ はAIから見えない
        cmd += ["--device", "cloud", "--incognito", "--no-project"]
        cmd += ["--model", model] + (["--effort", effort] if effort else [])
        guide = CONDITIONS[condition][1]
        for path in [ROOT / "give_to_ai" / guide, *log_files(LOGS)]:
            cmd += ["--attach", str(path)]
    done = subprocess.run(cmd + ["-"], input=prompt, capture_output=True, text=True, encoding="utf-8")
    (work / "events.ndjson").write_text(done.stdout, encoding="utf-8")
    if done.returncode:
        sys.exit(f"Perplexity CLIが終了コード {done.returncode} で止まりました。\n{done.stderr[-1500:]}")
    config, session, credits = read_answer(work)
    (work / "logstash.conf").write_text(config, encoding="utf-8", newline="\n")
    return config, session, credits


def read_answer(work):
    """保存済みの回答から (設定, セッションID, 累計クレジット) を取り出す。"""
    session = credits = None
    for line in (work / "events.ndjson").read_text(encoding="utf-8").splitlines():
        event = json.loads(line) if line.startswith("{") else {}
        if event.get("type") == "session.started":
            session = event["thread_id"]
        elif event.get("type") == "turn.usage":
            credits = event.get("credits")
    text = (work / "answer.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```[^\n]*\n(.*?)```", text, re.S)
    return (max(blocks, key=len) if blocks else text), session, credits


def pplx(*args):
    """確認用のコマンドを実行し、表示内容を返す。失敗しても検証は止めない。"""
    done = subprocess.run([shutil.which("perplexity") or "perplexity", *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    return (done.stdout if done.returncode == 0 else f"取得できませんでした: {done.stderr}").strip()


def resolve_model(name):
    """指定された名前から (CLIに渡す名前, 記事に出すモデル名, 一覧) を求める。

    standard などのモードは中身のモデルが入れ替わるため、実行時点の表示を記録する。
    """
    text = pplx("--json", "computer", "models", "--efforts")
    try:
        catalog = json.loads(text)
    except json.JSONDecodeError:
        return name, f"{name}（一覧を読めず、モデル名は未確認）", text
    wanted = name.lower()
    for mode in catalog.get("modes", []):
        if wanted in (mode["mode"].lower(), mode["label"].lower()):
            actual = mode.get("description", "").split(" · ")[0]
            return mode["mode"], f"{actual}（{mode['label']}モード）", text
    for model in catalog.get("models", []):
        for speed in [{"model": model["model"], "label": "Normal"}, *model.get("speeds", [])]:
            suffix = "" if speed["label"] == "Normal" else f" {speed['label']}"
            if wanted in (speed["model"].lower(), (model["label"] + suffix).lower()):
                return speed["model"], model["label"] + suffix, text
    names = [m["mode"] for m in catalog.get("modes", [])] + [m["label"] for m in catalog.get("models", [])]
    sys.exit(f"モデル「{name}」が一覧にありません。\n使える名前: " + ", ".join(names))


def prepare_rules_only():
    """「決めごと4行だけ」の条件で使うファイルを、出力項目の一覧と依頼文から作る。"""
    rules, prompt = ROOT / "give_to_ai/rules.md", ROOT / "prompts/rules_only.md"
    if not rules.exists():
        fields = (ROOT / "give_to_ai/fields.md").read_text(encoding="utf-8")
        rules.write_text(fields.replace("# 出力項目の一覧", "# 出力項目と決めごと", 1).rstrip() + "\n" + RULES,
                         encoding="utf-8")
    if not prompt.exists():
        base = (ROOT / "prompts/no_spec.md").read_text(encoding="utf-8")
        prompt.write_text(base.replace("fields.md の項目に変換する", "rules.md の項目と決めごとに従って変換する", 1),
                          encoding="utf-8")


def write_header(a, listing):
    """記録の先頭に実行環境を書く。前の版で作った記録には、モデル名だけを書き足す。"""
    now = f"{datetime.now():%Y-%m-%d %H:%M}"
    model_line = f"使用モデル: {a.display}（{now}にCLIの一覧で確認）"
    if LOG.exists():
        lines = LOG.read_text(encoding="utf-8").splitlines()
        if not any(x.startswith("使用モデル:") for x in lines):
            at = next((i + 1 for i, x in enumerate(lines) if x.startswith("指定したモデル:")), 0)
            lines.insert(at, model_line)
            LOG.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return
    (LOG.parent / "models.json").write_text(listing + "\n", encoding="utf-8")
    say(f"開始: {now}")
    say(f"Logstash: {version(a.logstash, '--version').removeprefix('logstash ')}")
    cli = version(shutil.which("perplexity") or "perplexity", "--version").removeprefix("perplexity ")
    say(f"Perplexity CLI: {cli}")
    say(f"指定したモデル: {a.model} / 推論の強さ: {a.effort or '標準'}")
    say(model_line)


def read_used(raw_path=None):
    """Perplexity for Engineering枠の使用済みクレジットを返す。読めなければNone。"""
    text = pplx("computer", "usage")
    if raw_path:
        raw_path.write_text(text + "\n", encoding="utf-8")
    for line in text.splitlines():
        if "Perplexity for Engineering" in line:
            number = re.search(r"[\d,]+(?:\.\d+)?", line.split("Engineering", 1)[1])
            return float(number.group().replace(",", "")) if number else None
    return None


def read_used_settled(before):
    """反映が遅れることがあるため、増えて落ち着くまで最大90秒待つ。"""
    last = read_used()
    for _ in range(18):
        if before is None or last is None:
            break
        time.sleep(5)
        now = read_used()
        if now == last and now > before:
            break
        last = now
    return last


def credit(value):
    return "取得できず" if value is None else f"{value:,.2f}"


def spent(before, after):
    return None if before is None or after is None else after - before


def is_approved(config, conf):
    """外部コマンドや通信につながる記述があるときだけ、人に確認する。"""
    found = sorted({m if isinstance(m, str) else next(x for x in m if x) for m in RISKY.findall(config)}
                   | {m.group(0).strip() for m in RISKY_RUBY.finditer(config)})
    if not found:
        return True
    progress("")
    print(f"確認が必要な記述があります: {', '.join(found)}\n{conf.relative_to(ROOT)}")
    return input("内容を確認しました。実行しますか？ [y/N] ").strip().lower() == "y"


def stop(process):
    if process.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
        else:
            process.terminate()
        try:
            process.wait(60)
        except subprocess.TimeoutExpired:
            process.kill()


def command(logstash, conf, data):
    """Logstashの起動コマンドを作る。設定とログの置き場所は使い捨てのフォルダにする。"""
    settings = Path(data, "settings")
    settings.mkdir()
    for name, text in SETTINGS.items():
        (settings / name).write_text(text, encoding="utf-8")
    return [logstash, "--path.settings", str(settings), "--path.data", str(Path(data, "data")),
            "--path.logs", str(Path(data, "logs")), "-f", str(conf.resolve())]


def run_logstash(logstash, conf, log_dir, out_path, startup, quiet):
    """設定を動かし、出力が quiet 秒増えなくなったら止める。ログ末尾を返す。"""
    out_path.unlink(missing_ok=True)
    env = {**os.environ, "LOG_DIR": log_dir.resolve().as_posix(), "OUT_PATH": out_path.resolve().as_posix()}
    log_path = out_path.with_suffix(".log")
    # 読み取り位置の記録を毎回捨てるため、データフォルダは使い捨てにする
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as data, open(log_path, "wb") as log:
        process = subprocess.Popen(command(logstash, conf, data),
                                   env=env, stdout=log, stderr=subprocess.STDOUT)
        size, changed, started = 0, time.time(), time.time()
        try:
            while process.poll() is None:
                time.sleep(1)
                now = out_path.stat().st_size if out_path.exists() else 0
                if now != size:
                    size, changed = now, time.time()
                if (size and time.time() - changed > quiet) or (not size and time.time() - started > startup):
                    break
        finally:
            stop(process)
    return log_path.read_text(encoding="utf-8", errors="replace")[-3000:]


def syntax_check(logstash, conf):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as data:
        env = {**os.environ, "LOG_DIR": LOGS.resolve().as_posix(), "OUT_PATH": Path(data, "out.jsonl").as_posix()}
        done = subprocess.run(command(logstash, conf, data) + ["--config.test_and_exit"],
                              env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return done.returncode == 0, (done.stdout + done.stderr)[-3000:]


def check_environment(logstash):
    """必ず通る設定で試し、環境の問題をAIのミスとして採点しないようにする。"""
    with tempfile.TemporaryDirectory() as folder:
        conf = Path(folder, "ok.conf")
        conf.write_text("input { generator { count => 1 } }\noutput { stdout { } }\n", encoding="utf-8")
        ok, message = syntax_check(logstash, conf)
    if not ok:
        sys.exit("Logstashが正しく動きません。AIの設定ではなく、環境の問題です。\n\n" + message)


def find_logstash(path):
    """Logstashの実行ファイルを探す。AIに依頼する前に呼び、なければ止める。"""
    candidates = [path] if path else ["logstash", "/opt/homebrew/opt/logstash/bin/logstash",
                                      "/usr/local/opt/logstash/bin/logstash", "/usr/share/logstash/bin/logstash"]
    for candidate in candidates:
        found = shutil.which(os.path.expanduser(candidate))
        if found:
            return found
    sys.exit("Logstashが見つかりません。インストールするか、--logstash で場所を指定してください。\n"
             "探した場所: " + ", ".join(candidates))


def run_condition(a, root, condition, trial):
    """1つの条件を、練習用が全問正解するか上限に達するまで試す。"""
    base = root / f"{condition}_{trial}"
    summary, finished, rows, session = base / "summary.csv", {}, [], None
    title = CONDITIONS[condition][0]
    if (base / "done.json").exists():
        print(f"{title}（{trial}組目）は完了済みです。")
        return
    if summary.exists():
        with open(summary, encoding="utf-8-sig", newline="") as f:
            finished = {int(row[2]): row for row in list(csv.reader(f))[1:]}
    base.mkdir(parents=True, exist_ok=True)
    start = base / "start.json"
    if not start.exists():
        start.write_text(json.dumps({"used": read_used(base / "usage_before.txt")}), encoding="utf-8")
        say(f"\n■ {title}（{trial}組目）")
        say(f"  実行前の使用済みクレジット: {credit(json.loads(start.read_text())['used'])}")
    first_used = json.loads(start.read_text())["used"]

    prompt = (ROOT / f"prompts/{condition}.md").read_text(encoding="utf-8")
    solved = False
    for number in range(1, a.rounds + 1):
        work = base / f"round{number}"
        work.mkdir(exist_ok=True)
        conf, cost = work / "logstash.conf", work / "cost.json"
        if number in finished:
            session = read_answer(work)[1]
            rows.append(finished[number])
            feedback = (work / "feedback.md").read_text(encoding="utf-8")
        else:
            if conf.exists():
                config, session, _ = read_answer(work)
            else:
                progress(f"  {number}回目: AIに依頼中")
                before, started = read_used(), time.time()
                config, session, _ = ask_ai(prompt, work, condition, a.cli_model, a.effort, session)
                seconds = round(time.time() - started)
                progress(f"  {number}回目: クレジットの反映を待っています")
                cost.write_text(json.dumps({"credits": spent(before, read_used_settled(before)), "seconds": seconds}),
                                encoding="utf-8")
            used = json.loads(cost.read_text()) if cost.exists() else {"credits": None, "seconds": "-"}
            if not is_approved(config, conf):
                sys.exit("実行せずに終了しました。")

            progress(f"  {number}回目: Logstashで確認中")
            ok, message = syntax_check(a.logstash, conf)
            practice = holdout = (0, 0, [])
            if ok:
                held = ROOT / "answers/holdout_logs"
                run = lambda logs, name: run_logstash(a.logstash, conf, logs, work / name, a.startup, a.quiet)
                message = run(LOGS, "practice.jsonl")
                run(LOGS, "practice_again.jsonl")
                run(held, "holdout.jsonl")
                practice = compare(work / "practice.jsonl", ROOT / "answers/practice.jsonl",
                                   work / "practice_again.jsonl", LOGS)
                holdout = compare(work / "holdout.jsonl", ROOT / "answers/holdout.jsonl", None, held)
                feedback = report(practice)
                if not (work / "practice.jsonl").exists():
                    feedback += "\n\n出力がありませんでした。Logstashのログ末尾:\n\n" + message
                (work / "for_human.md").write_text("# 練習用ログ（AIに渡した）\n\n" + report(practice, True) +
                                                   "\n\n# 本番用ログ（AIに渡していない）\n\n" + report(holdout, True),
                                                   encoding="utf-8")
            else:
                feedback = "構文チェックに失敗しました。\n\n" + message
            (work / "feedback.md").write_text(feedback, encoding="utf-8")
            rows.append([title, trial, number, "OK" if ok else "NG", practice[0], holdout[0],
                         credit(used["credits"]), used["seconds"]])
            with open(summary, "w", encoding="utf-8-sig", newline="") as f:
                csv.writer(f).writerows([SUMMARY, *rows])
            say(f"  {number}回目: 構文 {'OK' if ok else 'NG'} / 練習用 {practice[0]}/19 / 本番用 {holdout[0]}/18"
                f" / 消費 {credit(used['credits'])} クレジット / AIの所要 {used['seconds']}秒")
        if feedback.strip() == "正解: 19 / 19 件":
            solved = True
            break
        prompt = (ROOT / "prompts/fix.md").read_text(encoding="utf-8") + feedback
    last_used = read_used(base / "usage_after.txt")
    say(f"  結果: {f'{number}回目で練習用が全問正解' if solved else f'{number}回で打ち切り'}")
    say(f"  実行後の使用済みクレジット: {credit(last_used)}（この条件の合計: {credit(spent(first_used, last_used))}）")
    (base / "done.json").write_text(json.dumps({"total": spent(first_used, last_used)}), encoding="utf-8")


def version(*command):
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [x.strip() for x in done.stdout.splitlines() if re.search(r"\d+\.\d+", x) and "JAVA" not in x]
    return lines[-1] if lines else "不明"


def main():
    global LOG
    p = argparse.ArgumentParser()
    p.add_argument("--model", required=True, help="一覧: perplexity computer models --efforts")
    p.add_argument("--effort", help="推論の強さ。省略するとモデルの標準")
    p.add_argument("--runs", type=int, default=1, help="繰り返す組数")
    p.add_argument("--condition", choices=["both", *CONDITIONS], default="both",
                   help="both は仕様書なしと仕様書あり")
    p.add_argument("--rounds", type=int, default=5, help="最初の作成を含む最大回数")
    p.add_argument("--logstash", help="省略すると自動で探す")
    p.add_argument("--startup", type=int, default=300, help="最初の出力を待つ秒数")
    p.add_argument("--quiet", type=int, default=15, help="出力が止まったとみなす秒数")
    a = p.parse_args()

    a.logstash = find_logstash(a.logstash)
    a.cli_model, a.display, listing = resolve_model(a.model)
    print(f"使用モデル: {a.display}")
    progress("Logstashの動作を確認中")
    check_environment(a.logstash)
    root = ROOT / "results" / ("run_" + re.sub(r"[^\w.-]+", "_", f"{a.model}_{a.effort or 'default'}"))
    root.mkdir(parents=True, exist_ok=True)
    LOG = root / "log_for_article.txt"
    write_header(a, listing)
    prepare_rules_only()
    conditions = ["no_spec", "with_spec"] if a.condition == "both" else [a.condition]
    try:
        for trial in range(1, a.runs + 1):
            for condition in conditions:
                run_condition(a, root, condition, trial)
    except KeyboardInterrupt:
        progress("")
        sys.exit("中断しました。同じコマンドで続きから再開できます。")

    rows = []
    for path in sorted(root.glob("*/summary.csv"), key=lambda x: (x.parent.name.rsplit("_", 1)[1], x.parent.name)):
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows += list(csv.reader(f))[1:]
    with open(root / "summary_all.csv", "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([SUMMARY, *rows])
    table = ["| " + " | ".join(SUMMARY) + " |", "|---" * len(SUMMARY) + "|"]
    table += ["| " + " | ".join(row) + " |" for row in rows]
    (root / "table_for_article.md").write_text("\n".join(table) + "\n", encoding="utf-8")
    print("\n" + "\n".join(table))
    print(f"\n記事に貼る記録: {LOG.relative_to(ROOT)}\n記事に貼る表: {(root / 'table_for_article.md').relative_to(ROOT)}")


if __name__ == "__main__":
    main()
