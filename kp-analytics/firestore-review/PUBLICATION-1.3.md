# KR Analytics Ver.1.3 公開パイプライン

対象はFirestore Emulatorの専用デモプロジェクト `demo-kr-analytics`。
公開契約の審査、本番Rulesとの統合、本番書き込み主体の確定は保留。

## 処理の流れ

承認済み採点エクスポート → 承認台帳のSHA-256と照合 → レースごとの検証・公開用フィールドの投影
→ 日次文書へ追記 → 匿名で日次文書を読み取り → レースカード・詳細画面と最終更新日時を表示。

採点エンジンから直接送信する処理はない。既存の採点出力を承認済みの人または経路が整形する。
正式出力に存在しないランク・買い目・採点日時などは補完しない。

## 入力契約案

エクスポートは UTF-8 JSON で `format: "kr_approved_scoring_export_v1"` と `records[]` を持つ。
承認台帳は別経路から用意し、`artifact_sha256`（ファイル全体）と
`approved_models[]`（`name`、`version`、`catalog_sha256`）を持つ。
ハッシュは承認台帳との一致を確認するものであり、台帳の真正性を保証する署名ではない。
本番に持ち込む際は、別途承認された担当者・保管先・検証手順を使用する。

| レコード項目 | 検証 |
| --- | --- |
| `race_date`, `venue_code`, `race_number`, `venue_name`, `grade`, `period` | 開催日（JST）と発走予定を照合。場コード2桁・R 1〜12 |
| `status`, `eligibility` | 正式採点の採用状態 `accepted` と発走前取得済み `verified_pre_race` |
| `capture_id`, `catalog_sha256`, `model_id`, `model_version` | 元スナップショットと採点規則の参照。モデル版とカタログSHA-256を承認台帳と照合 |
| `captured_at`, `cutoff`, `scored_at`, `scheduled_start_at` | タイムゾーン付きISO 8601。取得 ≤ 締切 ≤ 採点 ＜ 発走。公開時刻も発走前 |
| `score`, `rank`, `score_100` | 承認済み元スコアとランク。換算値が提供された場合だけその値を検証して表示。アプリと公開処理は換算式を計算しない |
| `display` | `tickets`、`lines`、`riders`、`breakdown`、`bank_adjustment`、`selection_reason`。欠損や未採点の詳細行は公開しない。0は有効値 |

公開先は既存の日次表示形式に合わせた `kr_analytics_daily_v1/{JST日付}`。
Ver.1.3の案では `races[].analysis` と、日次文書の `updated_at`・`race_keys` を追加する。
`updated_at` はEmulatorのコミット時刻。`race_keys` は公開済みの場コードとRの重複防止用索引。
ラインは `[{ "cars": [1, 2] }]` のように配列をマップで包む。Firestoreに直接の入れ子配列は保存しない。
モデル・版と採点日時は公開側にも保持する。取得ID、カタログハッシュ、内部メモは承認資料に留める。

## 保存・再実行

- 日付・場コード・Rを識別子とし、書き込み前の更新時刻を前提条件とする。競合時は最新文書を読み直し追記を再試行する。
- 同一バッチの重複行は拒否。既登録の内容が同じなら再利用し、異なるなら拒否する。
- Emulatorの書き込みルールはサーバーの `request.time` で締切を判定し、発走後の新規公開・既存レースの更新・削除を拒否する。通常閲覧者・管理画面ユーザーには書き込み権限を追加しない。
- 各レースの検証・保存結果を処理継続し、開始・終了時刻、処理件数、公開件数、レース単位の理由、成功時のコミット時刻をJSONに保存する。失敗したレースだけを修正して新しいレポート出力先で再実行できる。
- 旧版の既存日次文書は読み取り可能。追記用索引のない文書は自動移行しない。
  日次1文書のサイズ上限と同時更新数は本番承認前に実規模で評価する。

## 実行

```sh
# 既定はドライラン。Firestoreへ読み取り・書き込みを行わない
python publish_official.py --artifact official.json --approval approval.json --report dry-report.json

# 隔離環境の起動時に FIRESTORE_EMULATOR_HOST がセットされる
firebase emulators:exec --only firestore --project demo-kr-analytics \
  --config firebase.publisher-emulator.json \
  "python publish_official.py --artifact official.json --approval approval.json --report emulator-report.json --write-emulator"

# アクセス制御・再実行・ブラウザー一貫試験
firebase emulators:exec --only firestore --project demo-kr-analytics \
  --config firebase.publisher-emulator.json "python -m unittest -v emulator_test publisher_test"
```

テスト専用ライターは固定のループバック接続とエミュレーター限定の識別を使う。
`publisher-emulator.rules` のライター許可とテスト用トークンを本番に転用しない。
ブラウザー一貫試験は、Emulatorへ実際に保存した文書を匿名REST GETで取得し、
ブラウザーテストのFirebaseアダプターへ渡す。実データ・本番SDK接続の検証は未実施。
詳細表示の本番オプトイン設定は変更していない。

[GitHub Actions案](publication-workflow.yml.example)は自動実行対象外のフォルダに置いた。
起動・承認・失敗時の再実行方針は、本番公開契約、正式成果物、現行Rules差分、
IAM、実データを使った読み取りと表示の検証を済ませた後にレビューする。
既存の定期実行設定には差分がない。
