# KR Analytics 正式スコアリング仕様の復元と照合

## 結論と調査範囲

PR #7の基点は `8e03986469d8d110dda53ecc85cf14e9f51948ca`。対象リポジトリのリモート9ブランチ、公開タグ（0件）、PR #1〜#7と関連コメント、到達可能なコミット履歴、作業環境の提供資料を照合した。履歴にPDFへの参照とZIPからのファイル復元記録はあるが、正式Ver.2.1やA級チャレンジVer.2.2の採点表原本、承認記録、承認済み期待値は確認できなかった。 [PR #7](https://github.com/BBmathteacher/keirin-data2/pull/7) · [研究リリースPR](https://github.com/BBmathteacher/keirin-data2/pull/3) · [PDF差異の記載](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/CHANGELOG.md#L1-L8)

以下の分類は項目ごとに適用する。**正式承認済み**の配点項目は0件。**研究版のみ**はコードまたは設定から復元可能な範囲。**資料間で矛盾**には、旧資料が差異を明記したものと、研究実装の入口間で判定が異なるものを含む。原資料がない場合は差異の具体的な値を**未確認**とする。110点と選定条件は作業依頼に記載された共通要件として確認した。版別の配点承認を示すものではない。

## モデル別台帳

A/S級FⅠの点数は、決まり手条件、レース内指定項目1位、勝率、3連対率、競走得点1位の順。決まり手条件は該当する決まり手が5回以上かつ逃・捲・差・マークのうち単独最多。下表は主軸の加点を復元したもので、候補採用の必要十分条件は未確認。

| 正式台帳の枠 | 研究版で確認した適用・条件 | 主軸配点／小計 | 根拠 |
| --- | --- | --- | --- |
| 正式Ver.2.1 | **未確認**。研究チャレンジ出典欄には「Ver.2.1 and existing 0.9 settings」と記載 | 正式配点なし | [model_rules.json](https://github.com/BBmathteacher/keirin-data2/blob/12563491f77a0f7bbc3c25f0af558c92aa01d106/model_rules.json#L1-L85) |
| A級チャレンジVer.2.2 | **未確認**。承認済みとされる2.2の原本なし。下記A3研究モデルとの対応・変更点は未確認 | 正式配点なし | [独立した正式台帳](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/scoring/formal_models.json) |
| A級FⅠ逃げ | **研究版のみ**。A1/A2。先頭、相方は番手。逃げ、B1位、勝率50%以上、3連対率80%以上 | 10・10・10・5・5／40 | [model_rules.json](https://github.com/BBmathteacher/keirin-data2/blob/72ca55aa2a42cab03b272af751f93b9251c93474/model_rules.json#L86-L144) |
| A級FⅠ捲り | **研究版のみ**。A1/A2。先頭、相方は番手。捲り、捲り1位、50%以上、80%以上 | 10・10・10・5・5／40 | [model_rules.json](https://github.com/BBmathteacher/keirin-data2/blob/72ca55aa2a42cab03b272af751f93b9251c93474/model_rules.json#L146-L204) |
| A級FⅠ差し | **研究版のみ**。A1/A2。番手、相方は先頭。差し、差し1位、40%以上、70%以上 | 10・10・10・5・5／40 | [model_rules.json](https://github.com/BBmathteacher/keirin-data2/blob/72ca55aa2a42cab03b272af751f93b9251c93474/model_rules.json#L206-L265) |
| S級FⅠ逃げ | **研究版のみ**。S1/S2/SS。先頭、相方は番手。逃げ、B1位、40%以上、70%以上 | 10・5・10・5・5／35 | [model_rules.json](https://github.com/BBmathteacher/keirin-data2/blob/72ca55aa2a42cab03b272af751f93b9251c93474/model_rules.json#L267-L325) |
| S級FⅠ捲り | **研究版のみ**。S1/S2/SS。先頭、相方は番手。捲り、捲り1位、40%以上、70%以上 | 10・5・10・5・5／35 | [model_rules.json](https://github.com/BBmathteacher/keirin-data2/blob/72ca55aa2a42cab03b272af751f93b9251c93474/model_rules.json#L327-L385) |
| S級FⅠ差し | **研究版のみ**。S1/S2/SS。番手、相方は先頭。差し、差し1位、30%以上、60%以上 | 10・5・10・5・5／35 | [model_rules.json](https://github.com/BBmathteacher/keirin-data2/blob/72ca55aa2a42cab03b272af751f93b9251c93474/model_rules.json#L387-L446) |

### A3チャレンジ研究モデル

- **研究版のみ／主軸・番手**。逃げ5回以上は成立チェックで配点なし。先頭の3連対率75%、勝率40%を基準とし、未達は各0点。基準に達すると各10点を起点に、閾値から3・5ポイント単位で加点し、各加点上限は5点。番手3連対率は50%を基準に10点、5ポイント単位で増減（調整−10〜+10点）。コードは差を単位で割った値を0方向に切り捨てる。番手順位1/2/3/4位は20/15/10/5点、それ以外0点。欠損の場合の点数は未確定。 [rules.json](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/rules.json#L1-L35) · [challenge.py](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/challenge.py#L6-L27)
- **研究版のみ／ライン・減点**。本線3人+5、4人以上+10。別線逃げ最多−5、別線得点順位1位−5、別線勝率首位または勝率40%超なら−5を基準に、40%から5ポイント単位でさらに最大−5。若手1名につき−5、単騎−5、競り−20。判定に用いる別線・若手・競り等は明示入力であり、正式な抽出条件・重複減点の優先順は未確認。 [rules.json](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/rules.json#L36-L48) · [challenge.py](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/challenge.py#L30-L62)
- **研究版のみ／開催と計算順序**。防府+20、四日市−10、松阪−5。中立0は区分の設定値で、未登録場の既定値ではない。予選+10、準決勝・一般・選抜+5、決勝の配点は未確認。実装は先頭・番手→ライン→バンク・レース区分→監査小計の順で、正式スコアとランクを空欄にする。 [rules.json](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/rules.json#L49-L70) · [challenge.py](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/challenge.py#L65-L98)

### A/S級FⅠ 共通の研究条件

- **研究版のみ／相方・減点**。相方の優先項目は逃げが差し・マーク・得点・3連対率、捲りがマーク・差し・得点・3連対率、差しが逃げ・捲り・B・得点・3連対率。相方の数値閾値と配点は未実装。設定上の強敵減点は逃げ・差しモデルが強逃げ−10、捲りモデルは強逃げ−5。全モデルで強捲り−10、強差し−5、別線得点首位−5、競り−20。現行の文脈評価器が数値として返すライン減点は、明示された直接競りの−20のみ。強敵の定義、ライン人数、バンク上位7・下位3の点と根拠一覧、レース区分の点は未確認。 [研究設定](https://github.com/BBmathteacher/keirin-data2/blob/72ca55aa2a42cab03b272af751f93b9251c93474/model_rules.json#L86-L204) · [context_scoring.py](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/context_scoring.py#L19-L81)
- **研究版のみ／計算順序**。構成方式を選び、方式ごとに主軸の満点条件を評価し、次に相方・ライン・バンク・レース区分を評価する。集計するのは既知の主軸点と確認できたライン点まで。閾値未達の段階点は未定義で、正式点やランクは出さない。 [scoring_engine.py](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/scoring_engine.py#L29-L109) · [integration_v096.py](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/integration_v096.py#L52-L89)

## 資料間の差異と選定処理

| 分類 | 項目 | 確認内容 |
| --- | --- | --- |
| 資料間で矛盾の記録あり | チャレンジと参照PDF | 変更履歴とモデル設定に差異が残ると記載。PDF原本がなく、競合するセル・採用すべき版は未確認。復元した `rules.json` と `model_rules.json` 内のチャレンジ設定同士はJSON値が完全一致。 [履歴](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/CHANGELOG.md#L1-L2) |
| 研究入口間で挙動差 | FⅠが未確認の場合 | `model_rules.models_for` は開催区分なしでもA/Sモデルを列挙。`scoring_engine` はFⅠ以外を対象外とし、`run_pipeline` は開催区分が明示されたFⅠのみをA/S採点に渡す。`a_class.py` はA1/A2の記述統計、`s_class.py` はS1/S2/SSの記述統計とFⅠ確認状態を返す。 [モデル列挙](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/model_rules.py#L8-L16) · [実行入口](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/run_pipeline.py#L246-L262) · [A級](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/a_class.py#L4-L21) · [S級](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/s_class.py#L4-L11) |
| 研究版のみ／共通処理確認済み | 同率1位と候補総合点の同点 | 研究機能ブランチはレース内指標の同率首位に各1位点を与える。STEP 3Aは候補総合点が同点の場合、設定した全比較項目の値・状態が揃って一致した場合のみ同点候補を採用。不一致・欠損は不採用。正式モデル別の比較項目は未確認。 [研究ブランチ](https://github.com/BBmathteacher/keirin-data2/blob/b875105b2df0987a2ddcc0608cf9ec2f740bfd40/RESEARCH_SCORING_EVIDENCE.md#L17-L25) · [正式評価器](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/scoring/formal.py#L202-L238) |
| 共通処理確認済み／正式条件未確認 | 全候補独立採点・複数方式 | STEP 3Aは単一モデルについて全入力車番を独立評価し、最高点を選べる。研究統合は1候補の各方式を個別評価して返す。複数方式を跨ぐ最高点の集約は未実装。方式ごとの候補範囲、点数の比較可能性、同点時の共通抽出項目、判定不能方式の扱いの承認が必要。 [研究統合](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/integration_v096.py#L52-L89) · [正式評価器](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/scoring/formal.py#L183-L238) |

## 110点の検算と正式採点の判定

- **A級FⅠの3方式**は、研究設定の名目上限が主軸40＋相方35＋ライン15＋バンク10＋レース10＝110。主軸の5条件だけは合計40点と独立計算で一致した。
- **S級FⅠの3方式**は、主軸35＋相方40＋ライン25＋バンク5＋レース5＝110。主軸の5条件だけは合計35点と独立計算で一致した。A/Sとも、残る区分には採用条件・配点が不足しており、110点への実到達は未確認。 [名目上限検証](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/rule_validation.py#L4-L22)
- **A3研究モデル**は合成の明示入力で小計110を再現した。内訳は先頭3連対率90と勝率65で各15、番手3連対率100と得点順位1で各20、本線4人で10、防府で20、予選で10、減点なし。戻り値の正式点・ランクは空欄で、研究版の上限自体は未確定。この結果は110点の承認や実レースでの到達を示さない。 [研究小計と正式点抑止](https://github.com/BBmathteacher/keirin-data2/blob/8e03986469d8d110dda53ecc85cf14e9f51948ca/challenge.py#L88-L98)

正式採点可能なモデルは0件。全8枠を `blocked` のまま保持し、正式期待値テストは追加しない。保留解除には、Ver.2.1と承認済みVer.2.2それぞれの原本・承認日・差分、各方式の対象と候補抽出、全加減点・上限・適用順、同点と複数方式の集約規則、110点到達の承認済みサンプルと境界例が必要。
