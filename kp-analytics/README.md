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

## Ver.1.2 レースカードと詳細分析

Ver.1の日次文書を濃紺カードで表示する。表題画像は画面の先頭に置き、
押すと管理者・閲覧者モードを維持してホームへ戻る。
カードから詳細画面を開き、一覧へ戻ると元のボタンにフォーカスが戻る。
車番は白・黒・赤・青・黄・緑・橙・桃・紫の順。色と車番の数字を併記する。
[KEIRIN.JP 公式ガイド](https://keirin.jp/pc/dfw/portal/guest/campaign/navi/2021/original.pdf#page=4)

### 詳細投影の契約案

現行の公開契約とルール案の適用範囲は変えない。下記は将来の公開審査用であり、
現行の公開前バリデーターは未知フィールドを拒否する。
本番設定に詳細表示のフラグは入れていない。接続・契約が承認された後には、
公開用の検証と反映手順も更新する必要がある。
UIのフラグは表示制御であり、Firestoreの文書自体を保護する手段ではない。
未承認のデータは公開コレクションに格納しない。

隔離テストではWeb設定の `publicAnalysisContract: "official_analysis_v1"` と、
正式採点済み・正式点許可済みのレース内の `analysis.schema_version: "1"`、
`analysis.publication_status: "approved_official_analysis_v1"` を揃える。

| `analysis` 内の項目 | 表示 |
| --- | --- |
| `score_100` | 承認済みの0〜100の数値。元スコア `scoring.score` と別表示。欠損は空値 |
| `model.name`, `model.version` | 採用モデルと正式版 |
| `tickets[]` | `kind`（券種）と `cars`（元データ順の1〜9の整数配列）。買い目の表示のみ |
| `lines[]` | ライン別に車番を並べた配列。順序とグループは承認済みの入力に従う |
| `riders[]` | `car_number`, `name`, `grade`, `stats`。成績は期別、競走得点、得点順位、決まり手別回数、着順回数、率、S/H/Bのみを表示。率は百分率の数値 |
| `breakdown[]` | `label`, `points`。加減点は元の数値を表示 |
| `bank_adjustment`, `selection_reason` | 承認済み補正値と採用理由 |

元スコア、換算値、ランクはいずれも入力値をそのまま使い、UIでは算出しない。
換算の根拠や単位は承認側で確定する。欠損した数値は0に置換しない。
画面検証用の合成データは `ui_test.py` のモック応答だけで使用し、
通常画面に読み込まれるデータファイルには置かない。

Ver.1.3の追加公開項目、ドライラン、Emulatorでの公開試験は
[公開パイプライン](firestore-review/PUBLICATION-1.3.md)を参照。

Ver.1.4の確定結果の分離保存、検索、券種別判定、集計用データ構造は
[結果・過去データ](firestore-review/RESULTS-1.4.md)を参照。

Ver.1.5の週・月別統計、仮想購入条件、結果訂正の版管理案は
[統計データ](firestore-review/STATISTICS-1.5.md)を参照。

Ver.1.6の管理者領域については[管理者機能](firestore-review/ADMIN-1.6.md)、
承認・本番接続・PR統合は[最終チェックリスト](firestore-review/RELEASE-CHECKLIST-1.6.md)を参照。

## Ver.2.0 リリース候補

- [実データ復旧・照合](firestore-review/DATA-2.0-RECOVERY.md)
- [正式7モデルの公開契約・返還集計案](firestore-review/DATA-CONTRACT-2.0.md)
- [Firebase接続・バックアップ・復旧計画](firestore-review/RELEASE-PLAN-2.0.md)

管理者1名の方式は隔離検証用。既存の二者承認が既定。
隔離試験では専用クレームと操作ごとの期限付き許可を設定し、対象と理由を確認して再認証する。
公開データには反映されない。本番の利用にはこの方式の承認と別途の運用設計が必要。
