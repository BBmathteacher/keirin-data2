# KR Analytics 日次運用 統合候補（STEP 1・2）

統合ブランチ: `integration/kr-daily-ops`（mainへの統合・本番反映は未承認）

## 基準
| 役割 | ブランチ | SHA |
| --- | --- | --- |
| UI | `integration/kr-v20-rc` | `9f95188` |
| 採点 | `release/scoring-v1.0-research` | `8bb3749` |

共通の分岐点は `c826465`。両ブランチが変更したファイルの重複は0件で、テキスト上の競合はない。

## 既存ブランチの取込状況（38本・削除なし）
- UIの基準に包含: `main`, `feature/kr-analytics-v11`〜`v16`, `integration/kr-161-163`
- 採点の基準に包含: `feature/kr-a-class-integration`, `feature/kr-challenge-v22-official`, `feature/kr-challenge-v22-verification`, `feature/kr-seven-models`, `feature/scoring-v098-firebase-analytics`, `feature/scoring-v099-live-verification`, `fix/kr-step1-ci`〜`fix/kr-step4c-archive`, `integration/kr-steps-1-to-4c`
- 取り込まない（保留）:
  | ブランチ | 固有コミット | 理由 |
  | --- | ---: | --- |
  | `feature/kr-bank-characteristics` | 1 | 11月バンク調査。採点側は12月版バンクを固定済みで、監視ワークフローはSHA参照で利用 |
  | `feature/research-scoring-evidence` | 4 | 同率首位の順位点を変える研究版。承認済み正式配点との差分確認が必要なため取り込まない |
  | `fix/kr-step5a-pipeline`, `fix/kr-step5b-csv` | 1, 8 | オフライン再開型パイプライン。承認状況が未確認のため保留（STEP 4で再評価の候補） |
  | `research/*`（6本） | 9〜18 | 11月バックテスト。今回の最優先対象外 |

## 統合後の確認（ローカル）
- Python単体テスト 278件 OK、`kp-analytics/*.test.mjs` 11件 OK、`kp-analytics/ui_test.py` 6件 OK
- Emulatorを使わない firestore-review テスト4件 OK。Emulator必須の6件は STEP 5 で実施

## 既知の注意点
- `kr-v22-bank-monthly.yml`（毎月1日 09:00 JST、2027-01以降に `data/kr-v22-banks` へ書込み）はmain統合時点で定時実行が有効になる。
- `publish-analytics.yml` は研究用の `keirin_analytics_runs` 向け。公開表示用の `kr_analytics_daily_v1` 反映経路はまだワークフロー化されていない（STEP 3〜4）。
- `kp-analytics/admin.js`・`analytics.js`・`research.html` と `deploy/` は Docker 研究用。Pages の本番画面（`kp-analytics/index.html`）からは参照しない。
- 表示名は KR Analytics に統一。公開URLを変えないよう、ディレクトリ名 `kp-analytics/` は維持している。

## 決定事項（2026-12-07）
- 公開URLは `kp-analytics/` のまま維持する。表示名のみ KR Analytics。
- 月次バンク更新（`kr-v22-bank-monthly.yml`）は残す。更新データの品質検証、適用開始日、旧版の保存、ロールバックを確認してから自動実行を有効化する。
- 既存のChatGPT定期タスク（JST 07:30 モーニング・デイ発走前、12:00 ナイター・ミッドナイト発走前、翌01:00 前日の全国確定結果。保存先 ChatGPTライブラリ `/Keirin Data/YYYY/MM/`）は、新システムの正常稼働を確認するまで停止しない。GitHub Actions側の定時実行は重複を前提に設計する。
- mainへの統合、本番デプロイ、Firestore Rules変更は承認制。
