# Logstash × AI 検証キット

AIにLogstashの設定ファイルを書いてもらい、動かした結果を正解と比べ、間違いを伝えて直してもらう、という流れを自動で繰り返すスクリプトです。仕様書を渡すかどうかで、やり直しの回数、費用、時間がどう変わるかを比べられます。

くわしい結果は、Qiitaの記事「願うだけでは伝わらない ― Perplexity for EngineeringにLogstashの設定を頼んで分かった、仕様書に書くべきこと」にまとめています。

ログ、人物、サーバーは、すべて検証用に作った架空のものです。

## 用意するもの

- Python 3.10以降（追加のライブラリは不要）
- Logstash（8.17.0で確認）
- [Perplexity CLI](https://github.com/perplexityai/perplexity)と、Perplexityの有料プラン

実際に動かして確かめたのは、macOSだけです。LinuxとWindowsでは試していません。

## 使い方

```bash
# サインインし、使えるモデルを確認する
perplexity login
perplexity computer models --efforts

# 「仕様書なし」と「仕様書あり」を1組ずつ、3回繰り返す
python3 run_loop.py --model standard --runs 3

# 「決めごと4行だけ」を3回繰り返す
python3 run_loop.py --model standard --runs 3 --condition rules_only

# 別の会社のモデルで、1組だけ試す
python3 run_loop.py --model "GPT-6.3 Astra" --runs 1
```

途中で止まっても、同じコマンドで続きから再開できます。AIとの会話は1日で消えるので、続きは当日中に実行してください。Windowsでは`python3`を`python`に読み替え、`--logstash`で`logstash.bat`の場所を指定します。

結果は`results/`に入ります。

| ファイル | 内容 |
|---|---|
| `run_モデル名_default/log_for_article.txt` | 実行の記録 |
| `run_モデル名_default/table_for_article.md` | 点数、費用、時間の表 |
| `…/round1/logstash.conf` | AIが書いた設定ファイル |
| `…/round1/feedback.md` | AIに伝えた間違い |
| `…/round1/for_human.md` | 正解の値も付けた採点結果（人が見るとき用） |

## 中身

| 場所 | 内容 | AIに渡すか |
|---|---|---|
| `give_to_ai/spec.md` | 仕様書 | 「仕様書あり」だけ |
| `give_to_ai/fields.md` | 出力項目の一覧 | 「仕様書なし」だけ |
| `give_to_ai/logs/` | 練習用ログ 19件 | 渡す |
| `prompts/` | 依頼文 | 渡す |
| `answers/` | 正解データと、本番用ログ 18件 | 渡さない |
| `check.py` | 正解との照合 | 渡さない |
| `run_loop.py` | 作成、確認、修正の自動実行 | 渡さない |
| `tools/make_data.py` | ログと正解データの作り直し | 渡さない |

「決めごと4行だけ」で渡すファイルは、`run_loop.py`が`fields.md`から自動で作ります。

## 注意

- **費用がかかります。** 2026年12月にStandardモードで試したときは、「仕様書なし」と「仕様書あり」の1組で約305クレジット（約3ドル）でした。
- **AIが書いた設定を、手元のPCで動かします。** 検証専用の環境を使ってください。外部コマンドの実行や通信につながる記述を見つけると、実行前に確認を求めますが、すべてを見つけられるわけではありません。
- **`results/`は公開しないでください。** 組織の利用状況や会話のIDが入ります（`.gitignore`で除外しています）。
- **業務のログや個人情報は使わないでください。** 渡したファイルは、Perplexityのクラウドで処理されます。

## ライセンス

Apache License 2.0（[LICENSE](LICENSE)）です。著作権の表示は[NOTICE](NOTICE)にあります。

LogstashとPerplexityは、それぞれの会社の商標または登録商標です。このリポジトリは、両社が提供、承認するものではありません。
