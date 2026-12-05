# KR Analytics Ver.1.1.1

ブラウザーは既存の `auth-config.json` と Firebase アプリを共有し、JST当日の
`kr_analytics_daily_v1/{YYYY-MM-DD}` をサーバーから1件読み取る。
このパスは今回追加した公開表示用データ契約。既存の `keirin_analytics_runs`
は研究専用で正式スコア・ランクが空値のため、公開表示には使用しない。
スコア計算、Firestoreへの書き込みや権限変更はUIの対象外。

| フィールド | 値 |
| --- | --- |
| 文書の `schema_version`, `race_date` | 文字列 `"1"` とJSTの開催日 |
| 文書の `publication_status` | 公開承認済みを示す `approved_official_v1` |
| 文書の `races` | 開催日内で場コードとRが一意な配列 |
| `venue_code`, `venue_name`, `race_number`, `grade` | 2桁の文字列、開催場名、整数1〜12、級班ラベル |
| `scheduled_start_at`, `captured_at` | Firestore Timestampまたはタイムゾーン付きISO 8601文字列 |
| `period` | `day`、`night`、`midnight`。不明なら空値として全時間帯で表示 |
| `scoring.status`, `scoring.final_score_allowed` | 正式表示には `official_scored` と真偽値 `true` の両方が必要。`missing_data` は「欠損」 |
| `scoring.score`, `scoring.rank`, `scoring.scored_at` | 数値（実測0を含む）、SS／S／A／B／ランク外、Firestore Timestampまたはタイムゾーン付きISO 8601文字列 |

公開プロジェクションに含めるデータは公開承認済みの項目に限定する。
接続先の本番パスは読み取り確認時に HTTP 403 を返したため、文書の有無は未確認。
本番表示の検証には、管理者によるデータ契約・読み取り権限の確認と、承認済みデータの登録が必要。
画面は未登録・データ欠損・未採点・通信エラー・権限エラーを区別する。
評価スタンプの選択は登録済みランクに従う。点数からランクを計算しない。

## ローカル検証

Python PlaywrightとChromiumを用意し、ルートから `python kp-analytics/ui_test.py -v` を実行。
幅1280pxと390pxで、Firebaseモジュールを模擬して動作を検証する。
`KR_UI_CAPTURES` に既存ディレクトリを指定すると画面キャプチャを出力する。

本番接続のルール案と検証手順は[本番接続レビュー](firestore-review/README.md)を参照。
