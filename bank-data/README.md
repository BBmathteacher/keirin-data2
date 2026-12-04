# KR Analytics 全国バンク特性

初回の集計期間は **2026年11月1日〜30日（日本時間、両端を含む）**。2026年12月4日から見た直近の完了月を採用した。開催日数と級班の構成は競輪場によって異なるため、割合と併せてレース数を参照する。

## 保存ファイル

[2026-11](2026-11/) に初回のスナップショットを保存した。

| ファイル | 内容 |
| --- | --- |
| [bank_characteristics.csv](2026-11/bank_characteristics.csv) / [JSON](2026-11/bank_characteristics.json) | 場コード × 4区分のバンク諸元、件数、割合、期間、出典 |
| [national_rankings.csv](2026-11/national_rankings.csv) / [JSON](2026-11/national_rankings.json) | 4区分 × 3決まり手の全国順位 |
| [top7_bottom3.csv](2026-11/top7_bottom3.csv) / [JSON](2026-11/top7_bottom3.json) | 各順位表の上位7場・下位3場。同率の境界では全該当場を含む |
| [retired_banks.csv](2026-11/retired_banks.csv) / [JSON](2026-11/retired_banks.json) | KEIRIN.JPの廃止バンクレコード掲載7場 |
| [race_evidence.json](2026-11/race_evidence.json) | 日別開催・結果索引、場別諸元、レースの区分と決まり手、取得URL・日時 |
| [validation.json](2026-11/validation.json) | 照合結果、区分別の順位掲載数、欠損の場・区分 |

## 集計定義

- 級班はレースの区分で判定する。区分の略記は出走表の級班が一つの区分に収まる場合に確定する。全級班（男子）はA級チャレンジ・A級1・2班・S級の合計。ガールズは証跡に件数を残し、全区分の集計から除外する。
- 確定結果の1着を逃げ・捲り・差しに分類する。1着同着はそれぞれの勝者を1件とし、レース数は1件とする。原表の「ク」はその他に記録する。割合の分母はその他を含む全1着回数。中止・不成立は件数を記録し、割合の分母から除外する。
- 判定済みのレースがある場・区分で決まり手の出現がなければ実測の `0`。割合を確定できない項目はCSVでは空欄、JSONでは `null`。未取得・判定不能の結果が残る区分の状態は `incomplete` で、`observed_race_count` に確認済み件数を掲載する。
- 全国順位は `complete` の場で算出する。順位判定には丸め前の分数を使い、同率は同順位の競技順位方式（例：1位、2位、2位、4位）。上下の境界は同率の全場を含む。表示用割合は小数点以下6桁で保存する。
- `listed` は現行の場一覧に掲載される場、`suspended` は本場開催の休止を確認した場、`retired` は公式廃止バンク一覧の場。実際に開催したバンクで集計し、その期間の開催有無を `held_in_period` に記録する。向日町主催の京紅葉賞は実際の走路である奈良に計上。千葉は現施設の周長250mと最大傾斜42.6度を記録し、みなし直線距離は欠損とした。 [京都向日町競輪場](https://kyoto-mukomachikeirin.com/68793/) · [千葉市営競輪の再開時期](https://www.city.chiba.jp/keizainosei/keizai/koeijigyo/saikaijiki.html) · [千葉市250競走](https://www.city.chiba.jp/sogoseisaku/shichokoshitsu/kohokocho/dayori22/0701-12.html)
- バックテストでは、予測日時以降に入手した表の参照を防ぐため、`available_at <= prediction_at` を満たすスナップショットだけを使う。`available_at` は期間終了翌日の午前0時、収集時刻、集計時刻のうち最も遅い時刻。バンク諸元は取得日時点の公表値なので、過去の期間で走路の改修がある場合は当時の諸元を別途照合する。

## データ源

- 楽天Kドリームスの競輪場ページに掲載された周長・みなし直線・センター部路面傾斜を取得。開催日別一覧と結果索引を照合し、開催ごとの番組と結果詳細の1着決まり手を取得した。傾斜は原表記と十進度を保存する。 [競輪場一覧](https://keirin.kdreams.jp/stadium/) · [開催一覧の例](https://keirin.kdreams.jp/kaisai/2026/11/29/) · [同日の結果索引](https://keirin.kdreams.jp/raceresult/2026/11/29/)
- KEIRIN.JPの競輪場一覧とバンクレコードを調査し、周長と廃止場を照合。廃止場の旧電話投票コードは補助資料で確認した。 [競輪場一覧](https://www.keirin.jp/pc/jyolist) · [バンクレコード](https://www.keirin.jp/pc/dfw/portal/guest/data/bankrecord/bankrecord.html) · [旧電話投票コード](https://newikis.com/ja/電話投票)
- KEIRINCRAFTは会場別の男子全級班と全国の級班別割合を公開している。両方の区分を掛け合わせた同一期間の表を確認できなかったため、今回の集計にはレース単位の結果を採用した。 [会場別](https://yutakacraft.jp/keirincraft/column/bank-list) · [級班別](https://yutakacraft.jp/keirincraft/column/kimarite-share)

## 再実行

リポジトリのルートで実行する。取得キャッシュは再利用できる。

```sh
python -m pip install -r requirements.txt
python bank-data/collect.py 2026-11-01 2026-11-30 --cache /tmp/kr-bank-cache --output /tmp/kr-bank-evidence.json
python bank-data/build.py /tmp/kr-bank-evidence.json bank-data/2026-11
python bank-data/verify.py bank-data/2026-11
```

取得済みのスナップショットは `python bank-data/verify.py bank-data/2026-11` でネット接続なしに検証できる。検証はSQLiteの独立した件数集計と整数の交差積による順位計算を使用する。
