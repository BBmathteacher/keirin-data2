# KR Analytics 研究アーカイブの再利用とPR統合計画

## 12月3日の確認結果

| 項目 | 確認結果 |
| --- | --- |
| 保存記録 | 2026年12月3日、75レース、公式着順542選手行。暗号化保存473ファイル、元データ24,738,816バイト。保存時の発走前行は0 |
| アーカイブID | `2026-12-03-2004e515eef23511ad8775005a04299664352338cf69fe439f609ee236f1059b` |
| 保存先 | `keirin_research_archive_v1`。GitHubの成果物はJSON受領票 |
| 復元可否 | 現環境に許可された読取認証・元の復号鍵の設定がなく、正規に復元された別エクスポートも確認できなかった。原本の復元と再照合は未実施 |
| 結合を確認済みの件数 | 既存のオフライン原本では0レース・0選手。照合候補は12月3日の発走前39レース・271選手行だが、候補数は結合実績に含めない |
| 評価可能な研究予測 | 0件。作成時刻、取得ID、保存時ハッシュを伴う発走前固定予測を確認できなかった。事後リプレイの部分点は対象外 |
| 正式採点 | 8枠はblocked。設定・点数変更なし |

[保存ジョブ](https://github.com/BBmathteacher/keirin-data2/actions/runs/47144373518) · [JSON受領票](https://github.com/BBmathteacher/keirin-data2/actions/runs/47144373518/artifacts/15746157678) · [合致する原本が未取得の時点のレース別診断](backtest-step4b.md)

## 復元権限とオフライン受け渡し

正規の復元入口は `python -m research_archive --restore <archive-id> --out <new-isolated-directory>`。認可された隔離ランナーで既存の秘密情報供給手段を使用する。Firestoreプロジェクトに対する認証、対象コレクションのカタログ文書・ブロック文書の読取権限、保存時の鍵IDに対応するRSA秘密鍵が必要。既存CLIでは `FIREBASE_SERVICE_ACCOUNT_JSON` が認証と元鍵の両方に使われ、必要に応じ `FIREBASE_PROJECT_ID` でプロジェクトを指定する。鍵がローテーション済みなら、保存時の鍵を保有する認可済み環境での復元に限る。引数やログへ鍵を出さない。CLIの復元分岐はFirestore文書を読み、暗号化ブロックを認証復号・SHA-256検証して新規ローカルディレクトリに保存する。 `--date` と `--store` は復元に使わない。 [既存の復元実装](https://github.com/BBmathteacher/keirin-data2/blob/18707c4501dadcf49555bdbbeda40f040f6a5940/research_archive.py#L190-L224)

復元ディレクトリ全体と受領票を別々にオフライン環境へ渡す。受領票や追加ファイルを復元ディレクトリ内に混ぜない。今回追加した入口は認証情報を受け取らず、ネットワークに接続しない。

```sh
python -m backtest.archive_reuse \
  --pre-raw-dir /offline/connection-result-20261203 \
  --restored-dir /offline/restored-research-20261203 \
  --receipt /offline/archive-summary.json \
  --out /offline/pairing-20261203
```

復元ツリーのパスと全ファイルのSHA-256からアーカイブIDを再計算し、受領票のID・ファイル数・バイト数と照合する。原本を再解析し、開催日・レース数・確定着順のレース数と行数が受領票に一致する場合に限り処理を続ける。発走前は指定した早期原本から、着順は指定した復元アーカイブから採用するため、早期原本に混在していた着順を二重取込しない。双方の実体は保持する。

`archive-verification.json` に再照合したアーカイブIDと確認件数、`races.csv` と `report.json` に結合・不足・不一致を出力する。必要な場合だけ、STEP 4Bの契約を満たす `--predictions` と保存時に別途記録した `--prediction-sha256` を指定する。条件を満たす入力だけをSTEP 4A形式で保存する。公式結果から予測は作成しない。

## PRの統合順序と競合

調査時点で #4〜#11 はすべてオープンで、個別の指定ベースに対するGitHubの競合判定はすべて `MERGEABLE`。次の順序を維持し、承認前のマージ・付け替え・ブランチ削除は行わない。

| PR | 指定ベース | 内容 | 確認できたPRチェック |
| --- | --- | --- | --- |
| [#4](https://github.com/BBmathteacher/keirin-data2/pull/4) | `release/scoring-v1.0-research` | CI復旧、統合設計 | 成功 |
| [#5](https://github.com/BBmathteacher/keirin-data2/pull/5) | #4 | 構造化解析と保存 | PRチェックなし。#6以降の全テストに含む |
| [#6](https://github.com/BBmathteacher/keirin-data2/pull/6) | #5 | 複数日の原本検証 | 成功 |
| [#7](https://github.com/BBmathteacher/keirin-data2/pull/7) | #6 | 正式仕様台帳と評価器 | 成功 |
| [#8](https://github.com/BBmathteacher/keirin-data2/pull/8) | #7 | 正式仕様の調査資料 | PRチェックなし。文書のみ |
| [#9](https://github.com/BBmathteacher/keirin-data2/pull/9) | #8 | 採点固定とバックテスト | 成功 |
| [#11](https://github.com/BBmathteacher/keirin-data2/pull/11) | #9 | 発走前と結果の並行照合 | 成功 |
| [#10](https://github.com/BBmathteacher/keirin-data2/pull/10) | `main` | 全国バンクデータ。上記の採点・収集・バックテストの前提ではない | PRチェックなし |

1. #4→#5→#6→#7→#8→#9→#11→STEP 4Cの順に、研究リリース上で独立差分・回帰テストをレビューする。下位PRを取り込んだら次のPRだけを研究リリースに付け替え、GitHubの差分と新しいベース上のCIを再確認する。squash等で祖先関係を失う場合は作業用参照で下位差分を除いて積み直し、既存の作業参照を保持する。
2. #10の固有差分は `bank-data/` のみで、現在の `main` と競合しない。研究チェーンへブランチごと合流させる試算では、分岐由来の `.github/workflows/publish-analytics.yml` と `kp-analytics/index.html` で競合した。必要になった時点でバンクデータだけを独立レビューし、順位やバンク点の正式承認と分ける。
3. 研究リリースを `main` へ直に統合する場合も同じ2ファイルで競合する。公開URL、UI、認証、既存収集の差分を明示的に保全した統合作業ブランチを別に作り、公開候補の検査と分離したオフライン回帰を通す。今回の計画は本番切替の承認を含まない。
