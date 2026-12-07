# 2026-12-07 サービスアカウント鍵のログ露出と対応

## 経過（UTC）
| 時刻 | 事象 |
| --- | --- |
| 09:45:00 | 本番読み取り専用テスト（run 47793114050）開始。Secret `FIREBASE_PROJECT_ID` に鍵 JSON が登録されており、スクリプトが URL に組み込んだため、例外メッセージに秘密鍵がログ出力された（公開リポジトリ）。 |
| 09:47 頃 | 当該 run のログを削除（API で削除を確認、ローカルキャッシュも削除）。 |
| 〜09:56 | 利用者が旧鍵を削除、新鍵を発行し Secrets を更新。 |
| 09:56〜10:10 | 修正版テストを実行。`FIREBASE_PROJECT_ID` に再び鍵 JSON（2,363 文字）が入っていることを形だけで検出。値は出力していない（ログ検査で秘密情報 0 件）。 |

## 原因と恒久対策
- 原因: Secret の値を検証せずに URL に使った。複数行 Secret は GitHub のマスクが効かない。
- 対策（実装済み）: プロジェクト ID は公開値（`auth-config.json`）を使い、Secret は形の真偽値のみ確認。
  例外は種類名だけ出力。実行後にログを秘密情報パターンで検査してから参照する。

## 調査結果（読み取りのみ）
| 対象 | 結果 | 確認できない範囲 |
| --- | --- | --- |
| Firestore 文書 | 2 コレクション 1,507 件。作成・更新の最終時刻は 2026-12-03 16:01。露出以降の追加・更新なし。 | 削除と読み取りは検出不可（Data Access 監査ログ未有効、Spark で事後取得不可）。 |
| Firebase Auth | アカウント 1 件（管理者、2026-12-03 作成）。最終サインイン 2026-12-07 04:41（露出前）。新規アカウントなし。 | トークン更新 10:03:56（露出後）は既存セッションの自動更新とみられる。管理画面を開いていたかご確認ください。 |
| Cloud 監査ログ | 本番テスト用アカウントにログ閲覧権限がなく 403（権限は追加していない）。 | 管理操作（鍵作成、IAM 変更等）はコンソールでの確認が必要（下記）。 |

### コンソールで確認していただくこと
1. Google Cloud コンソール →「ロギング」→「ログ エクスプローラ」で次を実行し、09:45 以降の操作者と操作を確認。
   ```
   logName:"cloudaudit.googleapis.com%2Factivity"
   timestamp>="2026-12-07T09:40:00Z"
   ```
   自分以外の主体（サービスアカウント名を含む）による IAM 変更・鍵作成・ルール変更が無いこと。
2. 「IAM と管理」→「サービス アカウント」で、全アカウントの「鍵」タブを確認し、不要な鍵が残っていないこと
   （特に `firebase-adminsdk-fbsvc`。露出した鍵がどのアカウントの鍵だったかもご確認ください）。
3. Firebase コンソール →「Firestore」→「ルール」の履歴に、身に覚えのない公開が無いこと。

## 現在の鍵について
登録されている鍵は `firebase-adminsdk-fbsvc`（Firebase 既定の強い権限のアカウント）で、作成済みの最小権限
`kr-publisher` ではありません。本番書き込み前に、下記の鍵不要方式で `kr-publisher` に切り替えることを推奨します。

## 推奨: Workload Identity 連携（鍵不要、Spark でも追加費用なし）
GitHub Actions が実行ごとに短時間有効な ID トークンを受け取り、`kr-publisher` として動きます。鍵ファイルが存在しないため漏えいしません。
1. Google Cloud コンソール →「IAM と管理」→「Workload Identity 連携」→「プールを作成」
   - プール名 `github`、プロバイダ: OpenID Connect、発行元 `https://token.actions.githubusercontent.com`
   - 属性マッピング: `google.subject = assertion.sub`、`attribute.repository = assertion.repository`、`attribute.ref = assertion.ref`
   - 属性条件: `assertion.repository == 'BBmathteacher/keirin-data2' && assertion.ref == 'refs/heads/main'`
     （本番書き込みは main からのみ。読み取りテスト用に `refs/heads/ops/production-check` を加えるかは別途判断）
2. 「サービス アカウント」→ `kr-publisher` →「権限」→ プリンシパル
   `principalSet://iam.googleapis.com/projects/<プロジェクト番号>/locations/global/workloadIdentityPools/github/attribute.repository/BBmathteacher/keirin-data2`
   にロール「Workload Identity ユーザー」を付与。
3. プロバイダのリソース名（`projects/<番号>/locations/global/workloadIdentityPools/github/providers/<名前>`）を
   お知らせください（秘密情報ではありません）。ワークフローを `google-github-actions/auth`（`id-token: write`）に切り替えます。
4. 動作確認後、全サービスアカウントの鍵と Secrets `FIREBASE_SERVICE_ACCOUNT_JSON` / `FIREBASE_PROJECT_ID` を削除。
