# KR Analytics A級正式採点の仕様と版履歴

統合先は `release/scoring-v1.0-research`。発走前データを使う独立採点経路として取り込み、同ブランチの公開経路・S級・Ver.2.1・ランク基準・Firebaseを維持する。

| モデル | 正本・版 | 配点の上限と履歴 |
| --- | --- | --- |
| A級チャレンジ・逃げ | Ver.2.2。改訂前の基点はPR #15の `29b7774`、確定版は `3e3873c`、先行統合は `5139317` | 正式0〜120点。対象期・ライン先頭、競りのレース単位判定、バンク重複と欠損の区別を確定 |
| A級1・2班 逃げ・捲り・差し・統合 | Ver.1.0。PR #19の初版は `5cc4031` | 3方式とも到達上限115点。方式内比較後に同点の車番組で採否を判定。代表表示は逃げ→捲り→差し |
| 集計・照合 | PR #19の統合更新 | 配点変更なし。新規原本の注記・履歴を入力できる経路、同一レース照合の出典、確定結果の重複・時刻検証を追加 |

正本は [Challenge Ver.2.2](../scoring/v22/official/README.md) と [A級1・2班 Ver.1.0](../scoring/a12/README.md)。 [PR #15](https://github.com/BBmathteacher/keirin-data2/pull/15) · [PR #19](https://github.com/BBmathteacher/keirin-data2/pull/19)

## 新しく収集する原本の照合

1. 発走前に取得した出走表と、確定後に取得した結果を別の取得単位へ保存する。同一レースのキーは日本時間の開催日・場コード・レース番号。着順はさらに車番で照合する。元URL、取得時刻、原本のハッシュを保つ。
2. `collection.replay` で原本を別々に正規化する。複数取得があるレースは `backtest.parallel` の照合診断を確認し、使用する発走前の取得単位を明示して正規化入力を用意する。採点側は同一レースの複数スナップショットを検出した場合に停止する。
3. 発走前の出典に紐づく注記を取得IDキーのJSONに記録する。開催区分・レース区分・競り確認に根拠がない場合は、未採点を保持する。各級班の履歴ディレクトリを必要に応じて別々に渡す。
4. 採点成果物のSHA-256を固定し、別コマンドで確定着順を照合する。結果データの取得時刻と発走予定時刻、レースと車番、出典を検証する。同一行のコピーは1件として扱い、競合する確定結果や発走前時刻の結果は未照合にする。照合CSVには発走前の取得ID・締切と採用結果の取得ID・原本ハッシュ・取得時刻を残す。

```sh
python -m collection.replay --raw-dir /archive/prerace --out /tmp/kr-pre
python -m collection.replay --raw-dir /archive/confirmed --out /tmp/kr-result
python -m backtest.parallel --normalized-dir /tmp/kr-pre \
  --normalized-dir /tmp/kr-result --out /tmp/kr-pairing
digest=$(python -m scoring.a12.replay freeze --archive /tmp/kr-pre \
  --annotations /archive/a12-notes.json --challenge-annotations /archive/a3-notes.json \
  --out /tmp/kr-frozen.jsonl)
python -m scoring.a12.replay evaluate --frozen /tmp/kr-frozen.jsonl \
  --expected-sha256 "$digest" --outcomes /tmp/kr-result --out /tmp/kr-evaluation
```

上記の結果原本を取得する前に、可能な場合は `freeze` を発走前に実行しSHA-256を別途保管する。既存2原本の実データには一致着順が0件。対応する発走前・確定結果の取り込みから照合CSVと帯別集計までの経路は合成テストで確認した。合成ケースを実績の集計には含めない。

## 月次バンク更新の起動条件

- 既存の設定は毎月1日09:00 JST（UTC 00:00）を維持。月次データは直近3暦月、初回の定期版は2027年1月。2026年11月の初期版は両モデルの固定入力。
- GitHub Actionsの定期実行には既定ブランチ `main` に月次ワークフローと依存する2つのバンク生成モジュールが必要。ワークフローの有効化、履歴ブランチ `data/kr-v22-banks` に対する `GITHUB_TOKEN` の書き込み権限、取得元の公開データへの接続も必要。
- 確認時の既定ブランチは `main` で、月次ワークフローは登録されていなかった。Actionsの既定権限の取得はGitHub APIのHTTP 403で確認できなかった。YAMLは `contents: write` を要求する。実際の履歴ブランチへの書き込み可否は初回運用時の確認事項。
- 履歴は追記のみ。同一版の上書きは行わず、各採点締切に対して `available_at` を適用。既定ブランチへの反映と月次収集は別の運用工程。 [月次ワークフロー](../.github/workflows/kr-v22-bank-monthly.yml)
