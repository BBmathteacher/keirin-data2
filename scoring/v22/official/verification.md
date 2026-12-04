# A級チャレンジ Ver.2.2 精度検証

## 結果

| 指標 | 結果 |
| --- | ---: |
| 保存済み発走前データの検証対象 | 26レース |
| 正式採点 | 13レース、19候補 |
| 未採点 | 7レース |
| 対象外 | 6レース |
| 独立計算と一致した正式採点 | 13 / 13レース |
| 候補別項目点の一致 | 323 / 323件 |
| 採否・得点を含む検証全体 | 697 / 697件 |
| 不一致 | 0件 |
| 入力行を逆順にした再実行 | 26 / 26レース一致 |
| 合成ケースの到達点 | 120点 |
| 全回帰テスト | 234 / 234件合格（追加20件） |

未採点7レースの内訳は並び情報不足6レース、ジカ競りの判定資料不足1レース。対象外6レースは対象期の選手がいないため。正式採点した13レースでは、11月のバンク版がすべて判定締切後の公開だったため、暫定0点・欠損フラグを使用した。補正そのものは別途、11月版24場の順位と配点を独立実装で照合した。 [レース別CSV](evidence/races.csv) · [項目別CSV](evidence/race_items.csv) · [未採点・欠損](evidence/unscored_missing.csv) · [不一致](evidence/discrepancies.csv) · [検証JSON](evidence/validation.json)

独立実装は正式エンジンや配点設定を読み込まず、確定指示の配点を固定値で再計算する。率差の絶対値と床関数、同点のグループ化、バンクの逃げ1着回数の分数比較で照合する。単体テストの固定期待値は、式を手計算した値から設定した。複数候補の固定ケースでは番手点と重複減点を再点検し、期待値の転記を修正した。今回の検証指標は採点の計算一致率。確定着順と払戻を使用した予測成績の評価は含まない。

## 証跡と再現

対象はPR #12でも用いた2026年12月2日・3日の保存済み原本。レース区分を発走前の見出しから取得した。競り無しを確認した13レースは、並び予想と選手コメントの双方で番手と他選手の位置・作戦を確認し、原本のハッシュ付きで記録した。締切は各原本の取得時刻。採点プログラムは再解析出力の `pre_race_snapshot.json` だけを開く。 [原本12月2日](https://github.com/BBmathteacher/keirin-data2/actions/runs/46786143688) · [原本12月3日](https://github.com/BBmathteacher/keirin-data2/actions/runs/47061317635) · [発走前注記](evidence/annotations.json)

成果物IDは順に `15560141261` と `15696029073`。展開した `connection-result` のルートを `--raw-dir` に渡す。

```sh
python -m collection.replay --raw-dir /tmp/raw-dec02 --out /tmp/replay-15560141261
python -m collection.replay --raw-dir /tmp/raw-dec03 --out /tmp/replay-15696029073
python -m scoring.v22.official.validate \
  --archive /tmp/replay-15560141261 --archive /tmp/replay-15696029073 \
  --annotations scoring/v22/official/evidence/annotations.json --out /tmp/v22-reproduced
for name in races.csv race_items.csv discrepancies.csv unscored_missing.csv validation.json; do
  diff "scoring/v22/official/evidence/$name" "/tmp/v22-reproduced/$name"
done
```
