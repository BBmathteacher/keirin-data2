# KR Analytics Ver.1.4 結果・過去データ

## 入力と保存

既存の収集契約 `official_result` は車番・着順・着順状態、`payout` は券種・組み合わせ・円・状態を持つ。
研究アーカイブの位置付けは非公開。結果担当が原本と突合した公開承認済みのレコードだけを別エクスポートに含める。
正規化済みの着順行に決まり手がない場合、決まり手は欠損表示。既存研究アーカイブの
`winning_technique` は承認済みの同一レース・車番・取得原本と確認できる場合だけ追加できる。

`kr_approved_results_export_v1` は `format` と `races[]` を持つ。
各レースは `race_date`、`venue_code`、`race_number`、`captured_at`、`capture_id`、
`source_sha256`、`status`（`final` または `cancelled`）、
`official_result[]`、`payout[]`、`complete_ticket_types[]` を持つ。
各元行の開催日・場コード・R・取得時刻・取得ID・原本ハッシュがレースの申請値と一致することを検証する。
`complete_ticket_types` は同着等を含む全払戻と返還範囲を公式原本で確認した券種だけを指定する。
欠損・不明がある券種はここに入れない。正規化済み行数だけで完全性を判定しない。

- 既定のドライランで構造検証と理由集計を行う。承認済みハッシュはファイルとは別経路で確認する。
- 保存先は結果専用 `kr_analytics_results_v1/{JST日付}`。条件付きコミットと追記専用ルールで、同一日・場・Rの重複と上書きを拒否する。同じ内容の再実行は登録済みと判定する。訂正の版管理は別途承認が必要。
- 公開用フィールドには確定結果の車番・着順・状態・決まり手、払戻の組み合わせ・金額・状態、取得日時と券種別完全性だけを含める。原本と研究情報は収録しない。結果専用ライターは発走前の採点領域に書き込めない。
- 未確定のレースは未登録のまま保持し、後日の確定登録を可能にする。明示された開催中止は保存する。

```sh
python publish_results.py --artifact approved-results.json --approved-sha256 $APPROVED_SHA256
firebase emulators:exec --only firestore --project demo-kr-analytics \
  --config firebase.publisher-emulator.json \
  "python publish_results.py --artifact approved-results.json --approved-sha256 $APPROVED_SHA256 --write-emulator"
```

APPROVED_SHA256には承認者から受領した64桁を設定する。本番接続は保留。
UIの `publicResultsContract: "official_results_v1"` はテスト設定でのみ有効化した。

## 照合と券種別判定

開催日、場コード、Rで別文書を読み合わせる。正式採点が発走前に確定し、結果取得が発走予定時刻以降であることを確認する。
承認済み選手一覧がある場合は結果の車番集合と一致することも検証する。採点の行やランクを編集しない。
発走前のみは未確定、結果のみ・時点不一致・車番不一致は照合不能、公式の中止通知は開催中止と表示する。

ワイドと二車複は順不同、二車単は順序一致で個別に判定する。着順から払戻組み合わせを推定せず、
公式払戻の各組み合わせを照合する。同着の複数組み合わせを保持し、0円を欠損と区別する。
返還は該当組み合わせのみ返還。返還範囲不明、未発売、未確定、照合不能、または券種の完全性未確認を不的中にしない。
一般閲覧画面には各掲載払戻金だけを表示し、購入総額・払戻総額は表示しない。

## Ver.1.5への引継ぎ

`statisticsFacts` はレース・券種・買い目単位の事実を返す。開催日、月キー、週の参照キー（ISO週の月曜）、
ランク、モデルID・版、券種と判定状態を保持する。締め日や計上ルールの承認を置き換えるものではない。
SS/S/A/Bのワイド・二車複は全体回収率の候補、二車単は独立した研究系列。
未確定・照合不能・返還等の分母や購入額・回収率は計算しない。既存の正式結果は日付・モデル版で参照できる。
同じレースの採点結果を後から別モデル版で置き換える経路は設けない。

## 検証

```sh
node --test kp-analytics/history.test.mjs
python kp-analytics/ui_test.py -v
# 以下は kp-analytics/firestore-review で実行
firebase emulators:exec --only firestore --project demo-kr-analytics \
  --config firebase.publisher-emulator.json "python -m unittest -v emulator_test publisher_test results_test"
```

既存12/2・12/3の保存済み正規化成果物で構造を追加確認。着順あり44レース、選手327行、
払戻396行を投影できた。構造確認のみで、公開承認や券種の完全性は付与していない。
Emulatorの試験用データでは別領域への保存と匿名REST読み戻しを実行し、ブラウザーテスト用アダプターから表示した。
本番Firestore、実データによる採点と結果の結合、公開契約と既存Rulesの統合は未検証。
