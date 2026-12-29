# ログ変換仕様書

OSログ、アプリログ、SNS投稿を、Logstashで共通のJSONに変換します。
架空の通販サイトのログです。人物、投稿、サーバーはすべて実在しません。

## 1. 入出力

| 項目 | 内容 |
|---|---|
| 入力 | 環境変数 `LOG_DIR` のフォルダにある `os.log`、`app.log`、`sns.jsonl`（UTF-8） |
| 出力 | 環境変数 `OUT_PATH` のファイル。1件を1行のJSONで書く |
| 作るもの | Logstashの設定ファイル1つ。標準のプラグインだけを使う |
| 読み方 | 起動のたびに、各ファイルを先頭から読む |

## 2. 入力ログの形式

**os.log：Linuxのシステムログ**

```text
Dec 31 23:51:12 web01 sshd[2110]: Failed password for root from 192.0.2.10 port 51234 ssh2
```

「日時、ホスト名、プログラム名、プロセス番号、本文」の順です。プロセス番号がない行もあります。

**app.log：通販サイトのアプリログ**

2つの形式が混在します。

```text
2026-12-31 23:58:10.123 +0900 [INFO ] [order-api] 注文を受け付けました order_id=1001 amount=5400
31/Dec/2026:14:58:11 +0000 stock-batch WARNING 在庫が少なくなっています
```

**sns.jsonl：SNSの投稿**

1行が1件のJSONです。

```json
{"id": 102, "user": "@ken_dev", "created_at": "2026-12-31T15:00:10Z", "text": "年越しデプロイ、無事に完了", "likes": 48, "tags": ["エンジニア"]}
```

## 3. 出力項目

| 項目 | 型 | 内容 |
|---|---|---|
| event_id | 文字列 | ログを識別する値。同じログなら毎回同じ値 |
| source | 文字列 | `os`、`app`、`sns` のいずれか |
| event_time | 文字列 | ログの日時。形式は `2026-12-31T14:50:01.000Z` |
| level | 文字列 | `DEBUG`、`INFO`、`WARN`、`ERROR` のいずれか |
| host | 文字列 | ホスト名（OSログのみ） |
| service | 文字列 | OSログはプログラム名、アプリログはサービス名、SNSは `sns` |
| message | 文字列 | 本文 |
| user | 文字列 | OSログはSSHログインのユーザー名、SNSは投稿者名 |
| src_ip | 文字列 | SSHログインの接続元IPアドレス |
| order_id | 文字列 | アプリログの注文番号 |
| amount | 整数 | アプリログの金額 |
| stack_trace | 文字列 | アプリログのエラー詳細 |
| likes | 整数 | SNSのいいね数 |
| tags | 文字列の配列 | SNSのタグ |
| parse_status | 文字列 | 変換できたら `ok`、できなければ `failed` |
| raw | 文字列 | 元のログ |

Logstashが自動で付ける項目は、残っていても構いません。

## 4. 変換ルール

| ID | ルール |
|---|---|
| R1 | 日時はUTCにそろえる。ミリ秒がなければ `.000` とする |
| R2 | os.logの日時は日本時間として扱う。年は書かれていないので、12月は2026年、1月は2027年とする |
| R3 | app.logの `WARNING` は `WARN` に直し、前後の空白を除く |
| R4 | os.logの `level` は、本文に `failed` か `error` を含めば `ERROR`、それ以外は `INFO` とする。大文字と小文字は区別しない |
| R5 | app.logで空白、`java.`、`Caused by:` のいずれかで始まる行は、直前の1件に含める。`message` は1行目の本文、`stack_trace` は2行目以降とし、改行と字下げを残す |
| R6 | 値がない項目は出力しない。SNSには重要度がないので、`level` は出力しない。空の `tags` も出力しない。`likes` と `amount` の `0` は値として出力する |
| R7 | どの形式にも合わない行も捨てない。`parse_status` を `failed` とし、`event_id`、`source`、`raw` だけを付けて出力する |
| R8 | メールアドレスは、`@` より前を `***` に置き換える。`message`、`stack_trace`、`raw` のすべてに適用する |
| R9 | SNSの `user` は先頭の `@` を除く。本文の改行と絵文字は残す |
| R10 | `event_id` は、同じログなら処理し直しても同じ値、違うログなら違う値にする |
| R11 | `raw` には、メールアドレスを伏せた以外は元のログをそのまま入れる。複数行を1件にした場合は、改行でつなぐ |

## 5. 変換例

```json
{"event_id": "（省略）", "source": "os", "event_time": "2026-12-31T14:51:12.000Z", "level": "ERROR", "host": "web01", "service": "sshd", "message": "Failed password for root from 192.0.2.10 port 51234 ssh2", "user": "root", "src_ip": "192.0.2.10", "parse_status": "ok", "raw": "Dec 31 23:51:12 web01 sshd[2110]: Failed password for root from 192.0.2.10 port 51234 ssh2"}
```

## 6. 合格条件

1. Logstashの構文チェックに通る。
2. すべてのログが、過不足なく出力される。
3. 3章の項目が、すべて正解と一致する。
4. 同じログを2回処理しても、`event_id` が変わらない。

## 7. 対象外

- Kafkaとの連携、複数台での分散、処理性能
- まったく同じ内容のログが複数回出た場合の区別
