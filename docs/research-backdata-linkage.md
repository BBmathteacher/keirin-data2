# 研究用バックテスト統計の BACK DATA 連携設計（案・未実装）

状態: 設計のみ。本番 Firestore への書き込み、Firestore Rules の変更、アプリへの反映は、
集計結果の確認後に管理者が承認するまで行わない。

## 1. 前提と分離方針

- 研究データ（2026年12月の遡及採点）は、発走後に取得した出走表を Ver.3.0 で採点したもの。
  正式な事前採点ではないため、正式運用成績（kr_analytics_daily_v1 / kr_analytics_results_v1 から
  アプリが算出する BACK DATA）とは**合算しない**。
- 研究データの原本（出走表・選手データ・採点内訳・結果）は非公開リポジトリ keirin-data に置き、
  Firestore やこの公開リポジトリには置かない。連携するのは**集計値のみ**（件数・的中数・購入額・払戻額・率）。
- 採点基準・ランク・ポイント・仮想購入条件・二車単なしは現行のまま。
- 管理者限定のアクセス制限を維持する（閲覧は kr_admin の管理者のみ）。

## 2. 連携するデータ（1か月 = 1文書）

保存先（案）: `kr_admin_v1/research_stats/months/{YYYY-MM}`

```
{
  "schema_version": "research_stats_v1",
  "month": "2026-12",
  "label": "研究用・遡及採点（発走後取得）",
  "source_commit": "<keirin-data のコミット>",   // 集計元を後から特定するため
  "code_ref": "<keirin-data2 の採点コード>",
  "generated_at": "...",
  "coverage": { 日別: 収集レース数・採点可能数・欠損項目数・結果あり数 },
  "modes": {
    "bank":    { "flat_100": {グループ: {ワイド/2車複: races, eligible, hits, refunds, wager, returned}},
                 "policy":   {...} },
    "no_bank": { 同上 }
  },
  "bank_transitions": { "SS->S": n, ... }
}
```

- グループ: rank:SS/S/A/B/ランク外、model:7モデル、week:週開始日、month、week_rank、model_rank、
  bank_available / bank_before_available。
- 選手名・車番・オッズ・個別レースの買い目は含めない（個別レースの検証は非公開リポジトリで行う）。
- 大きさは 1 文書あたり数十 KB 以内（Firestore の 1 MiB 制限に十分収まる）。

## 3. Firestore の読み書き回数・容量

- 書き込み: 月 1 回の確定時 + 日次更新を行う場合でも 1 日 1 回（1 文書の上書き）。
- 読み取り: BACK DATA の研究タブを開いた時に 1 回（当月 + 前月で最大 2 回）。
- 無料枠（読み取り 5 万/日・書き込み 2 万/日・保存 1 GiB）に対して無視できる量。

## 4. 書き込み経路（要承認・選択肢）

非公開リポジトリには Firebase の資格情報がなく、追加しない方針。集計値を公開リポジトリ側の
既存の書き込み経路へ安全に渡す必要がある。

- 案 A（推奨）: 集計 JSON を keirin-data2 側の新しい復号鍵（Actions secret、サービスアカウントではない）
  に対応する公開鍵で暗号化し、keirin-data2 の研究用ブランチへ暗号文のみを置く。
  keirin-data2 の発行ワークフローが既存の FIREBASE_SERVICE_ACCOUNT_JSON で 1 文書だけ書き込む。
  サービスアカウントの追加・権限変更なし。必要な承認: secret 1 件の登録、ワークフロー追加、初回書き込み。
- 案 B: 既存の FIREBASE_SERVICE_ACCOUNT_JSON を keirin-data にも登録し、非公開側から直接書く。
  資格情報の複製になるため非推奨。
- 案 C: Firestore を使わず、管理者が非公開リポジトリのレポート（reports/backtest.json）を直接確認する。
  アプリ連携なし。追加作業・リスクが最も小さい。

## 5. Firestore Rules（要承認）

既存のルールには研究統計の置き場所がないため、次の 1 ブロックの追加が必要（他は変更しない）。

```
match /kr_admin_v1/research_stats/months/{month} {
  allow get: if admin() && month.matches('^[0-9]{4}-[0-9]{2}$');
  allow list, write: if false;
}
```

## 6. アプリ表示（既存デザインを維持）

- BACK DATA の既存カード・表をそのまま使い、期間タブの横に「正式運用 / 研究（遡及）」の切替を追加。
  既定は「正式運用」。研究表示の時は見出し下に
  「発走後に取得した出走表による遡及採点です。正式運用成績とは合算していません。」を常時表示。
- 研究表示の追加選択: バンク補正（あり / なし）、購入条件（100円均一 / 現行条件）。
- 研究表示ではランク外の参考成績と、バンク補正前後のランク移動表を折りたたみで表示。
- 正式運用の集計関数（statistics.mjs の measures / backDataSummary）には研究データを渡さない。
  研究データは別モジュールで読み、表示用の行に変換してカード描画関数だけを共有する。

## 7. 退行防止テスト（実装時）

- 正式運用表示の集計結果が、研究文書の有無で変わらないこと。
- 研究文書のラベルが無い・schema_version が異なる場合は表示しないこと。
- 非管理者は研究文書を読めないこと（Rules エミュレータテスト）。
- 研究文書に選手名・車番などの個別データのキーが含まれないこと（書き込み前の検査）。
