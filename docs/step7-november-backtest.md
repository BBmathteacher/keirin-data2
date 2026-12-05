# STEP 7 — 2026年11月の研究用バックテスト

PR #28の品質B出走表と、STEP 5の開催台帳・結果・払戻CSVをローカルで再利用する。新規取得は不要。入力ZIPおよび結果のレース別CSVは私的研究領域に置く。リポジトリに保存するのはプログラム・テスト・手順。

## 実行

研究用ブランチのルートで実行する。正式エンジンは研究リリースの固定コミットを別作業ツリーに展開する。

```sh
git fetch origin release/scoring-v1.0-research
git worktree add --detach ../kr-step7-reference 8bb3749bd09e60fe01eec94f0a17ad858480715b
digest=$(python -m research.november_backtest --reference ../kr-step7-reference freeze \
  --ledger /private/step5/races.csv --cards /private/step6/historical_racecards.csv \
  --out /private/november-frozen.json 2>/private/freeze-resources.json)
python -m research.november_backtest --reference ../kr-step7-reference evaluate \
  --frozen /private/november-frozen.json --digest "$digest" \
  --outcomes /private/step5 --out /private/november-step7
KR_STEP7_REFERENCE=../kr-step7-reference python -m unittest discover
```

- 採点工程は台帳からキー・開催区分・級班・レース区分・発走予定時刻・中止フラグだけを使う。確定結果と払戻は別コマンドで開き、採点ファイルのSHA-256を照合してから結合する。氏名と車番の全員一致を確認し、結果・払戻の取得資料が一致したレースを券種別に検証する。
- 品質Bの取得日時と原本URLを保存する。発走予定時刻はバンク参照の締切。取得日時を置き換えず、値の基準時点が発走前だったかは未確認として扱う。研究用の文脈検証を通過したデータだけを固定版の既存採点関数と独立検算に渡す。
- `ordinary` は品質Bを許容した研究用の通常条件で、競り未確認は未確認のまま。 `conditional_no_contest` は明示的に未確認のケースだけを競りなしと仮定した感度分析。競りありのレースは両条件で除外する。ラインを補完せず、個別レースの欠損はそのレースに隔離する。掲載ロスターを使用し、確定結果の欠場から採点時のロスターを修正しない。
- 11月の結果から作成した順位は11月の検索に使わない。公式レジストリの観測終了日と `available_at` を維持し、適用版がない場合は既存規定の暫定0点と欠損フラグを使う。同月バンクを使う感度分析は今回の出力対象外。
- 点数帯は有理数で判定し、5点刻みの全20帯を高い順で出力。未採点・対象外は未付番行に分ける。A級1・2班はFⅠ、FⅡ、合算を出力する。対象の開催範囲はSTEP 6と同様で、チャレンジはFⅡ、A級1・2班はFⅠ・FⅡ、S級はFⅠ。
- 券種ごとに1点100円の仮想購入。回収率は払戻総額÷有効購入総額。欠損・未発売・返還は無効として券種別に理由を残す。的中率の95%信頼区間はWilson方式。有効数0件は空欄。2車単は主役→相手と逆方向を別集計する。

## 成果物

`races.csv` は全レース×2条件、`model_breakdown.csv` は候補と項目別監査、`bands.csv` は5点帯・券種別統計、`a12_comparison.csv` はFⅠ・FⅡ比較、`quality.csv` は品質別、`unscored.csv` は未採点・対象外一覧。`settlement.csv` は券種別判定、`verification.json` は版と独立検算件数、`report.md` は月間報告。`resources.json` と採点時の標準エラーには各処理時間・出力サイズを記録する。データ購入費0円、新規取得リクエスト0。

私的な全月CSVを受領するまで、月間の得点分布や的中率・回収率は未計測。合成テストは実績に含めない。
