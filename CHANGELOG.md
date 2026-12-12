# 0.91
## KR Analytics Ver.3.0 最終独立検証

- 仕様書から満点・ランク境界・バンク配点を独立に照合する検証を追加。
- ライン構成に先頭・番手・後位・単騎と採点対象ラインを表示。ジカ競りは明示記載のみを根拠に表示。
- 内部採点に最大点・採点バージョンを保存し、ランク外の内訳と未採点のデータ取得状況を表示。
- 運用記録に予定時刻・保存件数・重複スキップ件数・Actions実行IDを追加し、月次バンク補正と過去補完も記録。
- 決まり手と内部表示項目の訂正候補を読み取りのみで出す訂正ツールを追加（本番適用は承認後、旧版を保管）。
- 詳細は [接続検証・引き継ぎ](docs/kr-v3-connections.md#最終独立検証2026-12-12fixv30-final)。

## KR Analytics Ver.3.0 接続整備

- 確定着順に掲載決まり手を接続。管理者専用の選手成績・ライン、採点内訳、過去データ、日次運用記録の表示を整備。
- 独立検証と復旧手順は [接続検証・引き継ぎ](docs/kr-v3-connections.md) を参照。

Added seven provisional model configurations and pipeline model identifiers. Existing challenge settings retained; differences from PDF remain unresolved. A/S F1 eligibility is not confirmed when meeting metadata is absent. No final scores are computed. Existing descriptive analysis retained. GitHub and Firebase not deployed.

## 0.92
Added snapshot_pipeline.py: strict timestamp/source checks, feature allowlist, result exclusion, missing-field audit. Review eligibility is not proof of source authenticity or scoring readiness. Existing pipeline remains descriptive.

## 0.93 research validation
Added static rule consistency checks; no race scoring or betting recommendations. Unresolved rules retained.

## A級1・2班 正式採点

- FⅠ・FⅡのA1/A2に逃げ・捲り・差しを追加し、各候補の内訳と方式別・統合の採否を保存。
- A級1・2班の決まり手別バンク順位を保持し、既存の月次集計を共用。
- チャレンジVer.2.2の回帰検証と、発走前に固定した採点の独立比較、確定結果との分離照合を追加。

### A級正式採点のリリース統合

- Challenge Ver.2.2最終仕様とA級1・2班 Ver.1.0の仕様・版履歴を固定。
- 今後の発走前資料と確定着順を分離して照合し、照合出典をCSVに記録。
- 研究リリースのCIで回帰・独立計算・保存済み証跡の再生成を検証。

### S級正式採点と全7モデル評価

- FⅠ S級の逃げ・捲り・差しを追加。A級の確定採点・採否を維持。
- 到達満点で厳密換算し、10集計の20区分と券種別の仮想購入指標を保存。
- S級の決まり手別バンク順位を既存月次処理に追加。

- 研究用の2026年12月バンク補正として9〜11月の実測集計を追加。12月開催86レースの厳密時系列と遡及研究の比較を別々に保存。

### 研究リリースの12月用バンク版 2026-12

- 全7モデルに2026年9〜11月の男子確定6,186レースを集計した正式版を採用。利用可能日時は2026年12月5日21:11:52 JST。
- 3級班の配点表と原資料をSHA-256で固定。厳密時系列と遡及研究の成果物を別々に保持。
