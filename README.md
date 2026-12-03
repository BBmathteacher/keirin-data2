# Ver.0.5 draft
Ver.0.4の既存評価処理を維持し、研究用の項目別集計と欠損監査を追加。正式得点・ランクは出力しない。既存配点は暫定であり、実データ検証・GitHub反映は未実施。
実行: python -m unittest discover -v

0.6: CSV integrity audit only. Existing 0.5 draft rules unchanged. Run python audit_v06.py riders.csv lines.csv --out audit.csv. No verified pre-race provenance or final scoring.

0.7: A1/A2 descriptive decision-type counts and shares only. No predictive scoring. Shares use sum of four recorded counts, not race starts. Source snapshot unverified.

0.8: S級の決まり手構成比を集計。F1開催区分・発走前時点は実データでは未確認。正式採点なし。実行: python audit_s_class.py riders.csv

## 研究版の統合実行

Python 3.12 で `python -m pip install -r requirements.txt` を実行してから、ライブ収集または保存済み原本の再処理を選びます。

```bash
python run_pipeline.py --date 2026-12-02 --out runs/live
python run_pipeline.py --raw-dir /path/to/collector-output --out runs/replay
```

`--date` を省略すると、収集プログラムは `TARGET_DATE` または日本時間の当日を使います。出力先には新しいディレクトリを指定します。

- `raw/` に収集した開催一覧・出走表・詳細 HTML と既存の抽出データを保存します。
- `converted/` に出走者 CSV、`audit/` に取得時点・欠損・着順回数からの率の検算、`analysis/` に記述統計と研究モデルの結果、`errors/` にログを保存します。

再処理には既存の収集形式 `detail_raw/manifest.json` と、各レースの `<race_id>.html` および `<race_id>.json` が必要です。抽出済みテーブルのうち、車番・級班と決まり手を含む出走者表、または「直近4ヶ月の成績」の複数行見出しを持つ出走者表を使います。識別できない表は変換エラーとして記録します。

モデル評価には、確認済みの原本に付与された `record_type: pre_race`、`source_status: verified_pre_race`、タイムゾーン付きの `fetched_at`・`start_at` が必要です。A級・S級の F1 モデルには明示的な `meeting_grade: F1` も必要です。ライブ収集では、原本に明記された開催日・発走予定時刻と取得時刻を照合します。時刻を確認できない場合は未確認のままとし、結果表がある原本は分析対象から外します。取得時点が未確認のデータの記述統計には、その状態が付きます。欠損は補完せず、ライン情報は欠損として監査します。研究モデルの結果には、A/S の明文化された条件を満たした項目の点数のみ掲載し、チャレンジの暫定配点・総合得点・最終ランクは掲載しません。

### Firebase と読み戻し

通常の実行では `firebase/payload.json` と `firebase/status.json` を生成し、Firestore へ接続せずに文書形式を検証します。JSON には、研究モデルの結果とレース・取得時点の監査を収録します。出走者名、収集原本、認証情報は収録しません。モデル対象が0件でも監査のみの文書を生成できます。

既存の認証変数が設定された環境では、Firebase Admin SDK（`python -m pip install -r requirements-firebase.txt`）を導入し、次のように実行できます。

```bash
python run_pipeline.py --out runs/firebase --publish-firestore
```

この実行は `keirin_analytics_runs` に新規文書を作成し、読み戻した文書全体を保存前の内容と照合します。一致した場合に `firebase/readback.json` を生成します。`--run-id` を指定する場合は未使用のIDを選びます。文書がサイズ上限に近い場合は保存前にエラーになります。

### KP Analytics 画面

既存の Firebase 認証変数をサーバーに設定し、Firebase Admin SDK を導入した環境で `python serve_analytics.py` を実行します。既定の接続先はローカルのポート3000です。読み取り専用 API は Firestore の公開時刻の降順で分析結果を調べ、研究用スキーマと監査件数が整合する最新の結果を表示します。Firebase の認証情報はサーバーで扱います。

レース名・発走予定時刻・ライン構成は収集原本の表示を使います。原本に掲載されているライン構成は「並び予想」と表示します。これらの項目を持たない既存の Firestore 文書は、該当項目を未取得と表示します。既存の管理者プレビューには件数と除外理由を表示します。この切り替えは認可機能ではありません。

GitHub Actions の `Publish scoring result to Firebase Analytics` で `verify_ui` を選ぶと、Chromium で実際の Firestore を読み、研究用画面と監査を検証します。`publish_firestore` も選ぶと、その実行で保存した文書を画面で検証します。既存の GitHub Pages は静的配信のため、この読み取り API にはサーバーの稼働が必要です。

### 管理者用の手動実行

管理者用の共有トークンをサーバー環境の `ANALYTICS_ADMIN_TOKEN` に設定し、`python serve_analytics.py --admin-state /path/to/private-state` で起動します。推測困難な32文字以上のASCII英数字を使い、ファイルやブラウザー配布物に含めないでください。管理者プレビューの「データ収集」で認証すると、各工程と一括実行、失敗工程の再実行が使えます。認証解除ボタンまたはページの再読み込みで、ブラウザーのメモリから認証情報を破棄します。

工程別に開始・終了時刻、件数、エラーを保存します。件数の単位は収集がレース、分析・監査が出走者行、保存・読み戻しが文書です。履歴は状態ディレクトリに保存し、画面に直近30実行を表示します。一括実行で失敗したときは後続工程を停止します。失敗工程を再実行した後は、残りの工程を個別に実行できます。Firebase の読み戻しに失敗した場合は、再実行時に同じ文書 ID と保存内容を照合し、既存文書を上書きしません。

管理画面と CLI／GitHub Actions は収集・分析・保存処理を共用します。管理画面と、Firestore へ書き込む GitHub Actions の手動実行は、同じ Firebase プロジェクトの `keirin_analytics_operations/active_run` を共有します。既存文書がある間は新しい実行を拒否し、連続実行中は収集前から保存・読み戻しまで保持します。書き込みなしのテストモードは Firestore に接続せず、共有ロックの対象外です。ライブ CLI を併用するときは `python -m analytics_lock run --executor cli -- python run_pipeline.py --out runs/live --publish-firestore` を使います。

ロックに自動有効期限はありません。実行ホストが落ちた場合は、`python -m analytics_lock inspect` で実行元と所有者を確認します。元のプロセスと Actions が停止済みであることを確認した管理者だけが、`python -m analytics_lock release --stopped-owner <owner>` で解除してください。Firebase アカウントには、この文書の作成・読み取り・削除権限が必要です。ブラウザーには渡しません。

### 公開構成

既存 GitHub Pages は `main` の静的配信で、サーバー側の Firebase 認証や履歴を扱えません。画面と API は同じ HTTPS オリジンのサーバーに配置し、Pages からそこへリンクする構成を推奨します。リバースプロキシで TLS、アクセス制限とレート制限を適用し、Python サーバーは外部へ直接公開しません。管理者状態は単一サーバーの永続ストレージへ置きます。認証情報はサーバーの秘密管理に保管します。参照専用の公開構成を分離する場合は専用の読み取り権限を使い、管理者用の書き込み権限を共有しません。Pages、Firebase のルール、既存の公開設定はこの実装では変更していません。

`deploy/compose.yaml` は、単一の Linux ホストに Caddy とアプリを配置する構成です。既存ホストを利用できれば追加サーバー契約は不要です。Caddy のみ80/443番を公開し、管理者 API を指定 CIDR とサーバーのトークン認証で制限します。アプリと Firestore の認証はサーバー内部で行い、実行履歴は名前付きボリュームへ保存します。プロキシ直前に CDN 等を追加せず、管理者は固定 IP または VPN の出口 IP を指定します。

公開ホストを用意できたら、DNS をそのホストへ向け、リポジトリ外の2つの秘密ファイルをコンテナの UID 10001 だけが読めるように配置します。一方にランダムな管理者トークン、もう一方に既存 Firebase プロジェクト用サービスアカウント JSON を設定します。次の4つの環境変数を設定し、研究版ブランチからデプロイします。

```bash
export ANALYTICS_HOST=analytics.example.org
export ANALYTICS_ADMIN_CIDR=203.0.113.10/32
export ANALYTICS_ADMIN_TOKEN_PATH=/protected/kp-admin-token
export ANALYTICS_FIREBASE_ACCOUNT_PATH=/protected/kp-firebase-account.json
docker compose -f deploy/compose.yaml up -d --build
```

GitHub Actions の手動実行で `verify_admin` を選ぶと、既存 GitHub Secrets を使い、両経路のロック競合、認証済み管理者の一括実行、Firebase 保存・読み戻し、画面反映を検証します。定時実行は設定していません。

### 研究データの永続保存

Actions の手動実行で研究版ブランチを選び、`archive_date` に日本時間の対象日（例 `2026-12-01`）を入力します。このモードは公開用コレクションと Pages を更新しません。集計の受領書だけを Actions の成果物にし、原本・変換結果・監査・エラーは別の Firestore コレクション `keirin_research_archive_v1` に保存します。 CLI では `python research_archive.py --date 2026-12-01 --out research-dec01 --store` を使えます。

復元後の `indexed/YYYY-MM-DD/場コード/RR/` に発走前・結果・事後に取得した選手表・取得情報を個別に配置します。`raw/`、`converted/`、`analysis/`、`audit/`、`errors/` と処理時間も同じアーカイブに保存します。「ライン」は原本の並び予想を保持します。確定結果の取得から発走前の情報は復元しません。

原本と成果物は圧縮後に暗号化し、内容ハッシュで分割保存します。既存チャンクを上書きせず、読み戻して復号・一致確認した後だけアーカイブの目録を登録します。当該実行で使ったサービスアカウントの鍵が復号に必要です。鍵を更新する場合、元の鍵を秘密管理下で保持してください。その鍵をサーバー側で設定した環境で `python research_archive.py --restore <archive-id> --out restored-run` を実行できます。データ量の報告は暗号化したチャンクの実測値で、Firestore の索引・文書などの管理用オーバーヘッドは含みません。

### 研究モデルの判定根拠

`analysis/evidence.json` には、選手ごとの出典URL、取得時刻と発走予定時刻、欠車、レース内順位、率の検算、並び予想、モデル別の使用数値・閾値・判定・理由を保存します。この詳細JSONはローカルの分析・監査用で、既存の公開用データには含めません。

競走得点と順位条件で使う回数（B、捲り、差し）は、同じ発走前スナップショットの出走者間で比較します。明記された欠車を除外し、同値は1位・1位・3位のように記録します。同順位に対する加点は保留します。対象項目の値が欠けた選手がいる場合は、その項目の順位判定を保留します。勝率と3連対率は、着順回数から再計算でき、監査で一致した値を使います。分母0の場合は原本の表示値と欠損理由を記録し、判定入力から外します。

原本の並び予想では、列の第1車を先頭、第2車を番手、他の列を別線として識別します。欠車がある場合も予想上の位置を繰り上げません。確認済みの相方・競り・ライン条件は別扱いとし、予想だけから配点しません。既存の配点設定を使い、総合得点・最終ランクは出力しません。
