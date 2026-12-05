# 2026年11月 全国競輪バックテスト準備

## 収集した範囲

日付は日本時間。既存のバンク調査の `race_evidence.json` を再利用し、KEIRIN.JPの全国開催日程と開催日×場を照合した。両者の230開催日×場が一致した。索引上のシリーズは82、レースは2,246（中止・不成立4を含む）。レース番号の分母は事前の開催日程と既存の当日結果索引に由来し、公開結果ページの車番と既存証跡の勝車を照合した。 [既存調査](https://github.com/BBmathteacher/keirin-data2/tree/b109f66cc8f1fd0ca98452217dd21601daa9e49c/bank-data/2026-11) · [公式開催日程](https://keirin.jp/pc/raceschedule?scyy=2026&scym=11)

全国1日の試行は11月29日の5開催54レース。照合後、チャリロトの公開ページを全230開催日×場に拡張した。確定着順と払戻はレース台帳とは別のCSVで保存した。発走予定は公開出走表索引を使い、開催時間帯は月間カレンダーを使用。年齢、期別、級班を含む結果由来の値は結果側にのみ収録した。 [結果の例](https://www.chariloto.com/keirin/results/81/2026-11-29) · [出走表索引の例](https://www.chariloto.com/keirin/athletes/2026-11-29/81) · [時間帯の典拠](https://www.chariloto.com/keirin/calendars/2026/11/grade)

取得は原則1秒に1リクエスト以下。ログイン・購入・外部有料サービス利用は0件。403・429では停止し、成功キャッシュは原子的に保存して再開時に再利用する。HTMLを一時キャッシュに圧縮して、成果物には抽出した競走事実と出典URL・取得日時・SHA-256を収録。ソースサイトのHTMLをGitHubや成果物ZIPへ配布しない。

## 過去出走表の基準時点

11月1日、2日、8日、29日の6レースについて、楽天Kドリームスとnetkeirinの過去出走表の競走得点を同じレース・車番で比較した。比較40件中27件一致、13件差異。欠車等で片側に有効値がない行は比較分母に入れていない。netkeirinの履歴ページでは、同じ選手の競走得点が開催によって異なる例が複数あり、全ページを現在の同一値で表示する挙動ではなかった。一方、ページには最新情報への更新に関する一般注記があり、数値を固定した基準日時や改訂履歴の証明は得られなかった。両サイトの差は丸めや集計条件の違いもあり得るため、差だけで更新の有無を断定できない。対照結果は `basis_probes.json` に記録した。 [楽天Kドリームスの例](https://keirin.kdreams.jp/kokura/racedetail/8120261128020001/) · [netkeirinの例](https://keirin.netkeiba.com/race/entry/?race_id=202611298101)

楽天Kドリームスの利用条件には無断コピー禁止の記載。netkeirinは私的利用の範囲を超える複製に承認が必要。KEIRIN.JPの公開開催日程は閲覧して突合したが、レース詳細の自動取得経路は許可一覧で確認できなかった。チャリロトの調査対象の過去詳細ページはオッズ中心で、採点用の通算項目を確認できなかった。過去出走表のデータ提供・保存条件と基準時点を確認できる経路が確保できるまで、数値の月次採点用採用は保留。後日取得でも、固定された時点の証明があれば候補にできる。 [楽天Kドリームス](https://keirin.kdreams.jp/info/sitepolicy/) · [netkeirin](https://keirin.netkeiba.com/info/kiyaku/) · [KEIRIN.JP](https://keirin.jp/robots.txt) · [チャリロト](https://www.chariloto.com/pages/terms/)

公開結果に付随する周回予想は `reference_line_forecast.csv` に分離。並びの基準時点、ジカ競り、選手の採点用成績が未確認のため、採点用 `racecards.csv` は列定義のみ。現在の選手成績やレース結果から補完していない。

## 7モデル向けの追加入力と適用条件

- A級チャレンジVer.2.2の独立実装はPR #15のブランチにある。開催グレード・級班に加え、**予選・準決勝・一般・選抜・決勝のレース区分、レース全体のジカ競り有無と出典、有効なライン全体と位置、出走回数の集計期間、バンク補正版の対象期間・利用可能日時**が必要。11月の実績から作ったバンク順位を同月の採点に使うと事後情報が混入するため、適格な過去版の有無を別途確認する。 [A級チャレンジ仕様](https://github.com/BBmathteacher/keirin-data2/pull/15)
- 作業基点の `scoring/formal_models.json` ではA級1・2班とS級の各3モデルが `blocked`。A級1・2班の正式識別子は `a_f1_*` でFⅡの適用承認や入力仕様を確認できない。旧 `a_class.py` はFⅡをグレードで除外しない記述統計。正式3モデルのFⅡ適用は別途仕様確認が必要。収集台帳にはA級1・2班FⅠとFⅡを区別して収録した。
- 過去の掲載時点と実取得時刻を別フィールドとする採点引き渡しは、承認済みモデルの入力仕様に合わせる。既存スコアリングや正式結合は今回変更していない。

## ファイルと再現方法

`official_calendar.csv`、`meetings.csv`、`races.csv` は開催・レース台帳。 `results.csv` と `payouts.csv` は月間統合。日別は `daily/YYYY-MM-DD/`。 `audit.csv` と `missing.csv` は取得・基準時点・結合の監査。 `coverage.csv` は日・場・級班・グレード別の取得率と欠損率。 `model_scope.csv` はユーザー指定の範囲に該当するレース数と採点可能件数。 `summary.json` は実測件数・容量と処理時間。中止・不成立は台帳に残し、通常の結果・払戻取得率の分母から除外した。

```sh
git show b109f66:bank-data/2026-11/race_evidence.json > evidence.json
python -m collection.november_fetch evidence.json result-cache --day 2026-11-29
python -m collection.november_fetch evidence.json result-cache
python -m collection.november_fetch evidence.json card-index-cache --kind cards
python -m collection.november_export evidence.json official-calendar.html result-cache output \
  --card-cache card-index-cache --char-calendar chariloto-calendar.html
```
