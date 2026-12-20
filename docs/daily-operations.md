# KR Analytics 日次運用（STEP 3・4）

> 2026-12-07 更新: 取得元を netkeirin に移行（`collection/netkeirin.py`、`collection/netkeirin_collect.py`）。
> ワークフローは 収集 → 検証・採点 → 自動承認 → 管理者専用Firestore（朝・昼）、確定結果・払戻金 → 管理者専用Firestore（翌1:00）を1ジョブで処理する。
> 成果物（Artifacts）は保存せず、ログは工程の状態と件数のみ。実行後に runner 上の原本を削除する。
> 手動実行の既定はドライラン（`production=false`）。定時実行は `KR_DAILY_SCHEDULE_ENABLED=true` のときだけ動き、本番に書き込む。
> `KR_LIVE_SOURCE_APPROVED` と `raw_run_id`・`frozen_run_id` は廃止。的中率・回収率は画面側で分析・結果の両ドキュメントから集計する。
> 以下の旧記述（main.py、Kドリームス）は経緯として残す。

対象ブランチ: `integration/kr-daily-ops`。mainへの統合、本番デプロイ、Firestore Rules変更は未実施（承認制）。

## 処理の流れ

| 時刻（JST） | モード | 処理 |
| --- | --- | --- |
| 06:20 | prerace | 収集 → 正規化・発走前判定 → 7モデル採点（凍結） → 承認用ドラフト |
| 12:30 | prerace | ナイター・ミッドナイトを収集し、検証・採点・承認を経て13:00までの公開を目標とする |
| 翌01:00 | results | 前日分の確定結果を収集 → 当日の凍結スコアと照合 → 的中率・回収率など |

- ワークフロー: `.github/workflows/kr-daily-ops.yml`。各工程の実体は `python -m daily_ops.run`。
- 2026-12-20 の午後時刻変更: 11:17 JST（02:17 UTC）に起動を予約し、準備後に12:30 JSTまで待機する。起動が遅れた場合は準備完了後すぐ収集する。13:00は公開目標であり、起動遅延・取得・検証時間によって遅れる場合がある。朝と翌1:00、手動実行、品質検証・既存データ保護は変更しない。
- 各工程は既存の承認済みCLIをそのまま呼ぶ（`collection.replay`、`scoring.seven.replay`、`seven_public_adapter.py`、`publish_official.py`）。配点・採用条件・除外条件・バンク補正・100点換算は変更していない。
- 工程ごとに `status.json` を更新し、前の工程の成果を残す。入力がない工程は「skipped」として記録し、実行しない。
- 発走前判定は `collection.replay` の既存判定に従う。発走後に取得した出走表は発走前データとして扱わない。
- 欠損と実測0は既存の正規化・採点の区別をそのまま使う。補完はしない。

## 収集（main.py）の変更

- 出走表1件・レース1件の取得失敗で全体を止めない。失敗は `collection_errors.csv` と `detail_raw/manifest.json` に記録する。
- `manifest.json` はレースごとに上書き保存する（途中停止時も取得済み分が残る）。
- `collection_status.json` に件数と結果（ok / partial / failed）を出力。全レース失敗または対象0件の場合だけ異常終了する。

## 公開（承認ゲート）

正式仕様（`kp-analytics/firestore-review/DATA-1.6.1.md`、`PUBLICATION-1.3.md`）では、ランク・買い目・ライン・内訳などは承認側の資料から取り、採点エンジンから推定しない。そのため prerace は `review/review-draft.json`（承認専用の項目は空欄、`approval_state: unapproved_draft`）までを作る。

承認済みの `approved-review.json` と承認台帳 `approval.json` がそろった場合だけ、次で公開投影を作成し、ドライランまたはデモEmulatorに書き込む。

```sh
python -m daily_ops.run publish --scores out/scores/report --snapshots out/normalized \
  --reviewed approved-review.json --approval approval.json --out publish-run [--emulator]
```

本番Firestoreへの書き込みは実装していない（STEP 6で承認後に設計）。

## 有効化の条件（リポジトリ変数）

| 変数 | 意味 | 既定 |
| --- | --- | --- |
| `KR_DAILY_SCHEDULE_ENABLED` | `true` で定時実行を有効化 | 未設定（手動実行のみ） |
| `KR_LIVE_SOURCE_APPROVED` | `true` でライブ収集を許可。取得元の利用条件の確認後に設定 | 未設定（既存の収集成果物 `raw_run_id` の再処理のみ） |
| `KR_V30_BANK_MONTHLY_ENABLED` | `true` で Ver.3.0 月次バンク補正（`kr-v30-bank-monthly.yml`）の定時実行を有効化 | 未設定 |
| `KR_BANK_MONTHLY_ENABLED` | 旧 `kr-v22-bank-monthly.yml` 用。Ver.3.0 の運用では使用しない | 未設定 |

既存のChatGPT定期タスク（同時刻帯に収集）は、新システムの正常稼働を確認するまで停止しない。両方を有効にすると取得元へのアクセスが重複するため、`KR_LIVE_SOURCE_APPROVED` を有効にする時点で、重複を許容するか、どちらか一方に寄せるかを決める。

## 月次バンク更新の安全対策

`kr-v22-bank-monthly.yml`

- 定時実行は `KR_BANK_MONTHLY_ENABLED=true` になるまで動かない。手動実行の既定は検証のみ（`push_data=false`）で、データブランチを更新しない。
- 品質検証: 既存の `bank-data/verify.py` と `scoring.*.banks publish` の検証を通過しないと保存しない。
- 適用開始日: 各版は観測期間と `available_at` を保持し、採点は既存の `available_at` 判定で版を選ぶ。2027-01より前の版は保存しない（既存仕様）。
- 旧版の保存: `data/kr-v22-banks` に月ごとのファイルを追加するだけで、既存ファイルは上書きしない（存在すれば処理を省略）。
- ロールバック: 採点に使うバンクはコード側の `scoring/*/banks/` と、明示した `--*-bank-dir` だけで決まる。データブランチへの追加は採点に自動では反映されない。問題のある版は、採点の入力に含めないことで切り戻せる。データブランチの履歴は削除しない。

有効化の前に、検証のみの手動実行で生成物と検証ログを確認し、承認を得る。

## まだ決まっていないこと（承認待ち）

- 取得元の利用条件（4サイト）。この作業環境からは4サイトとも到達できず、規約本文を確認できていない。
- 開催区分・レース区分・ジカ競りの注記（`annotations`）。既存の正式採点では目視照合した注記を使い、注記がないレースは未採点・保留になる。日次運用での注記の作成方法は未決定。
- ランクの決定方法。公開契約ではランクは承認資料で与える。点数からランクを決める基準は仕様にない。
- 06:20と12:30の両方で発走前に取得したレースについて、どちらの取得を正とするか。現在は実行ごとに別々に評価する。
- 二車単の方向、FⅡへの適用（保留のまま）。

## STEP 5での追加（詳細は [STEP 5 検証結果](step5-emulator-verification.md)）

- 公開は2段階。`--approval` なしで実行すると公開投影 `public-export.json` を作って停止し、そのSHA-256を `status.json` の `public_export_sha256` に記録する。承認担当がこの値を承認台帳に記載してから、`--approval` 付きで再実行する。
- prerace は日ごとに確認済みの注記を `--s-annotations`、`--a12-annotations`、`--challenge-annotations` で受け取る。指定がなければ注記なしとして扱い、確認が必要なレースは未採点のままにする。

## ランク基準（暫定）

ランクは `scoring/seven/rank_policy.json` の暫定基準（SS 80以上、S 75以上、A 70以上、B 60以上、60未満はランク外）で100点換算の厳密値から決める。承認用ドラフトには `rank_proposed` として記入し、承認担当が `rank` を確定する。公開変換は承認ランクが基準と一致しない行を拒否する。統計は5点刻み（`bands.csv`）とランク別（`ranks.csv`）の両方を出力する。

## 閲覧者・管理者の表示範囲（2026-12-07承認）

| 対象 | 範囲 |
| --- | --- |
| 公開データ `kr_analytics_daily_v1` と閲覧者画面 | SS・S・A・Bのみ。公開処理はランク外を `internal_only_rank` として公開せず、Emulator用Rules案でも拒否する。画面側でも二重に絞り込む |
| 管理者画面 | 内部データ `kr_admin_v1/internal_daily/days/{日付}` を読み、ランク外・未採点も表示（未承認の内部採点は「内部採点（未承認）」） |
| 内部データ | 承認用ドラフトの全レース（採点済み＋未採点・除外と理由）。`python -m daily_ops.run internal --draft review/review-draft.json --out internal-run [--emulator]`。追記のみで、後の取得で上書きしない |
| 公開の的中率・回収率 | SS・S・A・Bのみ（既存の `statistics.mjs`） |
| 研究用統計 | `bands.csv`（5点刻み）と `ranks.csv`（ランク外を含む）を全件で保存 |

採点エンジンは変更していない。本番の管理者読取（Rules・認証）はSTEP 6で設計する。

## 自動注記・自動承認・時間帯別収集（2026-12-07 承認分）

- 自動注記 `daily_ops/annotate.py`: 開催区分=`.raceinfo_contents-title .icon_grade`、レース区分=`.racecard_header span.status`、
  ジカ競り=並び予想と選手コメントの明示記載のみ（明示語→True、全車の材料が揃い記載なし→False、
  曖昧語・材料不足→None=未確認として保留し `annotations/unconfirmed.json` に出力）。
  管理者の確認・修正は `prerace --annotation-overrides`（capture_id ごとに contest/meeting/race_type、confirmed_by、reason 必須）。
- 自動承認 `daily_ops/approve.py` / `run auto`: SS〜B のみ、全品質検査（固定モデル台帳一致、発走前原本・時刻順、
  欠場なし、注記確定、選手成績完備、並び予想が全車を網羅、軸・相手一致、内訳合計=素点、場名・時間帯判明）を通過した
  レースだけを承認。券種はワイド・2車複（2車単は保留）。投影が承認レースと完全一致した場合のみ台帳に署名。
  履歴は `approval/approval-history.json`。
- 時間帯: 出走表の開催情報に明示区分（モーニング/ナイター/ミッドナイト）があれば優先、無ければ 1R 発走時刻
  （13時前=day、20時前=night、以降=midnight、暫定）。06:20=day、12:30=night+midnight。
  同一レースの再取得は、内部・公開とも追記のみで先の原本を保持し、発走後データは発走前として扱わない。

### 保存原本（12/2・12/3）での検証結果（CI）
| 項目 | 結果 |
| --- | --- |
| 開催区分 一致 | 86/86 |
| レース区分 一致 | 86/86 |
| ジカ競り 一致 | 77/86（逆判定 0、未確認保留 20/86） |
| 自動注記での採点 | 46 レース（人手注記 43、同一 42） |
| ランク | 全 46 件 ランク外（SS〜B 0 件） |
| 自動承認 | 0 件（公開候補なし）。全件で選手成績 H が原本未掲載のため品質検査不合格 |
| 開催区分の明示表示 | 保存原本の開催情報には無し（発走時刻規則で判定） |

## 欠損値（H など）の扱い（2026-12-07 承認）
- 公開分析スキーマ 2: 選手成績は「数値」または「null + `missing` に理由」。理由は `not_published`（原本未掲載）、
  `failed`（読取不可）、`not_applicable`（対象外）。実測 0 は数値 0 のまま。欠損を 0 で埋めない。
- 欠損が無いレースは従来どおりスキーマ 1。画面は欠損を「未掲載」等で表示する。
- 採点: 7 モデルとも、状態が ok/derived 以外の項目は欠損として扱い、採点に必要な項目が欠損すれば
  `unscored / required_input_missing`（採点保留）。H は 7 モデルの採点に使われないため、H の欠損は採点に影響しない。
- 投影の照合: 取得データで欠損の項目は、表示側も null かつ同じ理由でなければ除外（欠損を数値で公開しない）。
