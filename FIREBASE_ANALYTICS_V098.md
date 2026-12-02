# Ver.0.98 Firebase / ANALYTICS 接続仕様

## Firestore
- collection: `keirin_analytics_runs`
- document id: GitHub Actions input `run_id`
- schema_version: `0.98`
- status: `research_partial`
- final_score_allowed: `false`
- payload: Ver.0.96形式のモデル別研究結果

## GitHub Secrets
Repository Settings → Secrets and variables → Actions に以下を登録:
- `FIREBASE_PROJECT_ID`: Firebase project ID
- `FIREBASE_SERVICE_ACCOUNT_JSON`: サービスアカウント鍵JSON全文

鍵JSONはリポジトリやZIPへ保存しない。チャットにも貼らない。
サービスアカウントには対象Firestoreデータベースへの必要最小限の書込権限のみ付与する。

## 実行手順
1. `analytics_payload.json` をリポジトリに用意する（または workflow input で別パス指定）。
2. Actions → Publish scoring result to Firebase Analytics → Run workflow。
3. `run_id` を指定する。
4. 最初は `publish_firestore=false` で検証する。
5. Secrets登録後に `publish_firestore=true` を選ぶ。

## ANALYTICS側の読取契約
画面側は `keirin_analytics_runs` を読み取り、`status` と `final_score_allowed` を確認する。
`final_score_allowed=false` の間は「暫定分析」「部分点」と表示し、SS/S/A/Bや購入推奨を表示しない。

## 制約
- 今回はFirestoreへの書込アダプターと手動Actionsを追加。
- Firebase Hostingへのフロントエンド配信、ANALYTICS画面側の読取実装、実Firestore接続は未実施。
- 認証情報が未登録のため、実クラウドへの書込テストは行っていない。
