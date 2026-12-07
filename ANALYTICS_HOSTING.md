# ANALYTICS の公開構成

既存の GitHub Pages は公開リポジトリ `BBmathteacher/keirin-data2` の `main` を配信しています。現行の管理画面は Python の同一オリジン API を呼び出し、SQLite に実行履歴を保持します。Firebase のサービスアカウントと GitHub Actions の Secrets はサーバー側で扱います。

| 構成 | 管理者操作と処理継続 | 更新・認証 | 費用の見方 |
|---|---|---|---|
| Pages ＋ Actions ＋ Firestore | ANALYTICS のリンクから GitHub Actions を開き、研究版ブランチで一括実行。受け付け後は GitHub ホストランナーで続行 | GitHub のリポジトリ書き込み権限で操作し、Firestore の共有ロックを使用。読み戻し後に表示専用 JSON を生成し、後で承認済みの公開先へ配信する | 新規ホスト不要。公開リポジトリで標準 GitHub ホストランナーを使う場合、Actions の実行分は通常無料。Pages と Firebase は既存の利用上限に従う |
| Pages ＋ Cloud Run の実行窓口 ＋ Actions ＋ Firestore | ANALYTICS のボタンから Cloud Run が実行を受け付け、既存 Actions に委譲。応答後も Actions が処理を続行 | GitHub OAuth 等で利用者を認証し、管理者の許可をサーバーで検証。GitHub App の短命トークンをサーバーで発行して dispatch。公開側の表示は静的 JSON を再利用できる | Cloud Run は最小インスタンス0で従量課金。課金アカウントが必要。低頻度で無料枠内なら Cloud Run 自体は月額0 USDの目安だが、ビルド・イメージ保管・Secret Manager・転送、Firebase の超過分は別 |
| 現行の単一 Linux ホスト ＋ Caddy | 現行の画面から直接実行し、ホストが処理を継続 | 同一オリジンの API、CIDR 制限、管理者トークン、永続ボリューム、共有ロックを利用 | 手持ちのホストを使うなら追加契約不要。新規 VPS、ドメイン等の費用は契約先に依存 |

Cloud Run の費用は、実行窓口を短時間動かして処理を Actions に任せる場合を想定しています。例として、月100回・1回1秒・1 vCPU・512 MiBなら約100 vCPU秒・50 GiB秒・100リクエストに加え、起動・認証・状態確認の消費が発生します。最小インスタンス、適用リージョン、請求アカウント内の他の消費によって変わります。固定の予算上限としては扱わず、承認時に価格表と予算通知を確認します。

- [GitHub Actions の料金](https://docs.github.com/en/billing/concepts/product-billing/github-actions)
- [GitHub Pages の利用制限](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits)
- [Firestore の料金と無償枠](https://firebase.google.com/docs/firestore/pricing)
- [Cloud Run の料金](https://cloud.google.com/run/pricing)

## 今回のプレビュー

既存の手動ワークフローに `build_pages_preview` を追加しました。研究版ブランチで `publish_firestore` と同時に選ぶと、共有ロックの下で一括処理し、Firestore の読み戻し内容が保存前と一致した後に静的プレビューの成果物を生成します。現在のワークフローに Pages へのデプロイ権限や配信処理は加えていません。

生成物は、既存の画面資産と表示専用の `latest.json` です。Firestore の原本、実行ログ、管理者向け監査集計、配点、最終ランク、秘密情報は生成物に含めません。公開前に表示データの公開可否を確認します。画面内のリンクを閲覧できても、GitHub で一括実行できるのはリポジトリの書き込み権限を持つ利用者です。

## 承認後に必要な設定

- **GitHub の実行画面への遷移でよい場合**は、まず Actions の静的成果物を確認します。自動更新を承認する段階で、専用の Pages 配信先を決定します。既存 URL を使う場合は、現行ページを置換しないサブパス配信を別途承認し、Pages の配信方式とデプロイ権限を確認します。専用リポジトリに分離する場合は、公開成果物だけを配信する専用権限を用意します。
- **画面内のボタンで直接開始することが必須の場合**は、Cloud Run の課金アカウントとリージョンを承認し、利用者の認証・管理者許可リストと、対象リポジトリだけにインストールする GitHub App を設定します。App には workflow dispatch と状態確認に必要な権限だけを付与し、秘密鍵は Secret Manager に置きます。Cloud Run は最小インスタンス0とし、実行は既存 Actions に委譲します。実行時に Firebase の共有ロックを使用し、実行 ID を返して状態を照会する構成にします。

## 既存 URL への反映手順

配信中の Pages の基準は `c826465c0be76a9f284e90c0cd05d430e494b7af` です。この基準からトップページの転送、`/kp-analytics/`、バナー、既存 Firebase ログインを保持します。研究結果表示、管理者用 Actions リンク、公開用 `latest.json` を追加します。公開件数は収集したレース数と出走者行数です。画面は最後に成功した処理の状態・取得時刻・更新時刻を表示し、失敗した実行の詳細は GitHub Actions で確認します。

現在は Settings → Pages の Source が **Deploy from a branch**（`main`、`/`）で、`github-pages` 環境の許可ブランチは `main` のみです。以下の変更にはリポジトリ管理権限が必要です。

1. 既存の公開バックアップと、手動実行の `analytics-pages-preview-…` 成果物を確認する。
2. Settings → Pages → Build and deployment → Source を **GitHub Actions** に切り替える。Settings → Environments → `github-pages` の Deployment branches and tags で `release/scoring-v1.0-research` を追加する。必要なら既存ポリシーで承認者を設定する。
3. Actions → **Publish scoring result to Firebase Analytics** → **Run workflow** で `release/scoring-v1.0-research` を選び、`publish_firestore` と `deploy_pages` を有効にする。`input_file` は空欄、`verify_admin` は無効にする。承認を要求された場合は、成果物を確認してから `github-pages` のデプロイを承認する。
4. 既存 URL のトップページと `/kp-analytics/` を確認する。元に戻す場合は Pages の Source を **Deploy from a branch**（`main`、`/`）に戻す。厳密に以前の内容を復元する場合はバックアップの基準コミットを使う。

研究版ワークフローは収集から静的ブラウザー検証まで成功した場合にだけ、公開デプロイ用成果物を渡します。収集・読み戻し・公開候補の生成や検証に失敗した場合、デプロイ処理は開始されず、直前の正常な公開データが残ります。現在の公開サイトを構成するファイルの変更を将来配信するときは、基準コミットを見直してください。
