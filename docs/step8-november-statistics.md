# STEP 8 — 11月集計と統計画面向け反映候補

[STEP 7の手順](step7-november-backtest.md)に従い、更新版の `freeze` で採用レースと全7モデルの個別採用候補を同時に凍結する。旧版の凍結ファイルには個別モデルの採否がないため、元CSVから凍結し直す。確定結果・払戻は凍結後に読み込む。

```sh
python -m research.november_statistics --reference ../kr-step7-reference \
  --frozen /private/november-frozen.json --digest "$digest" \
  --outcomes /private/step5 --out /private/november-statistics
```

- `seven_model_bands.csv` は各条件・7モデルと統合採用の8系列・20帯・4券種方向の集計。
- `settlement_audit.csv` は券種単位の照合理由と払戻。研究用領域で管理する。
- `statistics-candidate.json` は反映候補。既存「統計データ」画面と同じ `eligible`、`hits`、`hitRate`、`returnRate`、`averageScore` を保持する。帯は100点換算値で、平均も同尺度。分母0の率はJSONの `null`。最終帯に100点を含める。件数・的中数・払戻総額はレース別の監査行から照合する。
- `research/statistics-candidate-view.mjs` は既存のパネル・テーブルのクラスと列構成で1条件・1モデル・1券種を表示する隔離用アダプター。既存画面の構成とルーティングは維持する。条件付きの参考結果と通常結果は別系列。2車単の両方向を分離する。
- 候補には `series: research_backtest` と `official_statistics_eligible: false` を付ける。既存の本番集計は発走前資料と確定済みランクを要求するため、品質Bの研究集計は現行のランク集計やFirestoreの日次文書に取り込まない。含める指標と除外条件はSTEP 7の仮想100円研究条件に限る。

## データの受け渡し

STEP 6の `historical_racecards.csv` とSTEP 5の `races.csv`、`results.csv`、`payouts.csv` をチャットの添付で渡す。元の納品ZIP（1つまたは2つ）のままでよい。共有ワークスペースに既に展開済みの場合は絶対パスを指定する。照合が必要な氏名を含むため、配布先は依頼者の私的研究領域とする。
