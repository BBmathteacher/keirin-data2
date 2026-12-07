# KR Analytics Ver.1.1.2 本番接続の判定

**本番反映は保留。** 現行Rules、当日分の公開承認済み正式データ、本番管理者認証について確認が残っている。

## 読み取り専用で確認したこと

| 2026-12-05 JST | 観測結果 |
| --- | --- |
| Firebaseプロジェクト | 既存Web設定の `analytics-57b49`、Firestoreデータベース `(default)` |
| 現行Rules | Rules APIの `releases/cloud.firestore` はHTTP 403 `PERMISSION_DENIED`。承認済みGoogle Cloud認証を利用できず、現行Rules本文と実差分は未確認 |
| 当日の公開日次文書 | `kr_analytics_daily_v1/2026-12-05` の匿名GETは403。文書の有無は未確認 |
| Firebase Auth | 公開プロジェクト設定の取得は200。承認済みドメイン一覧に `localhost`、`analytics-57b49.firebaseapp.com`、`analytics-57b49.web.app`。一覧だけでは実際の公開ホスト、認証プロバイダーの設定、管理者ログインの成功は確定しない |
| 研究系 | 既存公開アダプターは `keirin_analytics_runs` に研究ステータスを保存する契約。研究ブランチの正式8枠はblocked。別管理のA級チャレンジVer.2.2についても、対象日付の正式出力と公開承認の証跡は未確認 |

PR #20の変更は `kp-analytics/` 内だけ。収集、採点、バックテスト、公開ワークフロー、画像には差分がない。ルール案単体の隔離試験で研究領域への匿名アクセスを拒否した。本番の既存主体が従来の操作を維持できるかは、現行Rules取得後に統合版で比較する。GitHub Actionsの研究保管・公開アダプターに使うサービスアカウントの実効IAM権限も未確認。

## 管理者から必要な情報と権限

| 担当 | 操作 | 必要権限・提供物 |
| --- | --- | --- |
| Rules管理者または閲覧担当 | 現在有効なRulesのリリース、ルールセットID、本文を取得 | `firebaserules.releases.get` と `firebaserules.rulesets.get`（例 `roles/firebaserules.viewer`）。Firebase ConsoleのFirestore Rules表示でも取得可能 |
| 採点責任者・公開承認者 | 対象日の正式成果物と承認証跡を提示し、公開範囲を承認 | モデル版、採点済みデータ、取得／発走／採点時刻、原本またはハッシュ、公開対象レース一覧。研究結果と混在しないこと |
| Firestore閲覧担当 | 承認済み公開パスの日次文書の存在と照合 | `datastore.entities.get` を持つ認可済み主体で日次文書を指定してGET。広いデータ取得権限を一般閲覧者へ付与しない |
| Auth管理者・試験担当 | 承認済みドメイン、メール／パスワード設定、指定UID、公開ホストを確認。許可されたアカウントでブラウザーのログイン、モード切替、ログアウトを検証 | 設定読取は `firebaseauth.configs.get`。アカウントのメタデータを確認する場合は `firebaseauth.users.get`。ログイン試験は管理者本人がパスワードを入力し、記録に残さない |
| 公開データ担当 | 承認済み投影を所定の公開パスへ登録 | 実際の担当者・サービスアカウントは未指定。登録承認後のみ `datastore.entities.create`、差し替えも承認する場合は `datastore.entities.update`。必要に応じて `datastore.entities.get`。Rulesを経由しない書き込み経路は専用主体に限定し、承認済みツールでパスを固定する |
| Rules反映担当 | 承認された統合版の適用と旧Rulesへの復旧 | 新規ルールセット作成は `firebaserules.rulesets.create`、既存リリースの切替・復旧は `firebaserules.releases.update`。広い権限をブラウザーや一般閲覧者へ渡さない |

公開項目は開催日、場コード・場名、R番号、級班、時間帯、発走予定・データ取得・採点日時、正式スコア・ランク、公開承認状態とスキーマ版。評価スタンプは既存画像をランクに応じて表示する。選手詳細、内部メモ、研究スコア、計算根拠、原本、認証情報は公開文書へ含めない。

### 管理者の読み取り専用取得手順

認可済み端末の `gcloud auth print-access-token` で得たOAuthトークンをBearerヘッダーに使用する。端末で認証情報を表示・共有しない。

1. `GET https://firebaserules.googleapis.com/v1/projects/analytics-57b49/releases/cloud.firestore` の `rulesetName` と更新時刻を保存する。
2. `GET https://firebaserules.googleapis.com/v1/{rulesetName}` で `source.files` を取得し、安全な作業領域に保管する。共有時は外部依存名等を確認する。
3. `GET https://firestore.googleapis.com/v1/projects/analytics-57b49/databases/(default)/documents/kr_analytics_daily_v1/{JST日付}` で対象文書を個別に確認する。未登録と403を区別し、結果は有無と件数を報告する。正式性は採点責任者の承認済み成果物と照合する。
4. Firebase ConsoleのAuthenticationで「Sign-in method」「Settings → Authorized domains」と指定UIDを確認する。正式公開URLのホスト名を運用責任者から確定し、一覧と照合する。ブラウザーのログイン試験で結果を確認し、一覧だけで可否を判断しない。

## 承認後の反映とロールバック

1. 本番RulesのルールセットID、既存サービスの保有権限、公開UI版、対象日次文書の有無を記録する。
2. 現行ソースをベースに公開専用matchだけを組み込む。再帰・広域matchを含めた実差分を確認する。Firestoreは重複matchの許可をOR評価するため、専用matchだけの拒否では既存の広域許可を打ち消せない。既存の研究主体・通常ユーザー・匿名主体のアクセスを現行版と統合版でEmulator比較する。
3. 既存ドメイン・管理者UIDを承認済み環境で確認する。許可フィールドのみを含む正式投影を検証ツールで検査し、停止条件と復旧担当者を合意する。承認者は、Rules差分、公開データ、担当・実効IAM、対象ドメイン、反映手順、mainへの統合を承認する。
4. 承認後に限り、公開文書を検証・登録してから統合Rulesへ切り替える。登録時点で既存Rulesがすでに匿名公開を許さないことを手順2で確認する。匿名で当日文書を取得し、研究領域・一覧が拒否されることを確認する。公開画面で正式点、日時、スタンプと権限表示、管理者ログインを確認する。本番で拒否を試す目的の書き込みは行わない。
5. 誤公開、既存処理への影響、認証障害があれば切替を停止し、保存した旧ルールセットを既存リリースに再指定する。研究領域のアクセス、匿名拒否、管理者ログインを再確認し、必要であれば承認済みの方法で旧UIへ戻す。公開用データは保持し、削除・補正は別途責任者が承認する。ルール変更だけで遮断できない場合は公開経路の停止を責任者へエスカレーションする。

## 再試験結果

- PR #20作業ブランチでChromiumのUI／模擬認証回帰4件、Firestore Emulatorのルール／公開前検証6件が成功。
- STEP 5Bの研究作業ツリーで収集・採点・バックテストを含む既存回帰223件が成功。既存コードは変更していない。
- 本番の現行Rulesを使った差分試験、正式データ表示、管理者ログインは未検証。
