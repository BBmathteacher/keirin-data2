# 招待制研究アプリへの変更（2026-12-07 方針）

方針: 管理者と少人数の友人による無料・招待制。匿名アクセス禁止。閲覧者は管理者が招待・許可。
独自スコア・分析・統計は招待者に表示。収集元の詳細データは管理者のみ。取得元の利用条件は引き続き遵守。

## 1. 認証設計
| 項目 | 設計 |
| --- | --- |
| ログイン方式 | メール＋パスワードのみ（Firebase Authentication）。匿名・自己登録は無効 |
| 閲覧者 | 管理者がアカウントを作成し、カスタムクレーム `kr_viewer: true` を付与した人だけ |
| 管理者 | `kr_admin: true`（既存） |
| 取り消し | クレーム削除＋アカウント無効化（最長 1 時間でトークン失効。即時は「無効化」で再ログイン不可） |
| Rules での判定 | `sign_in_provider == 'password'` かつクレーム。匿名ログインやサービスアカウントの独自トークンは、クレームがあっても拒否 |
| サイト本体 | GitHub Pages の HTML/JS は誰でも取得できるが、データは Rules で招待者以外に返らない |

## 2. データの分け方
| データ | 置き場所 | 閲覧 |
| --- | --- | --- |
| 承認済みレースの独自分析（点数・ランク・券種・内訳・選定理由・バンク補正・モデル） | `kr_analytics_daily_v1/{日}` | 招待者・管理者 |
| 結果・統計 | `kr_analytics_results_v1/{日}` | 招待者・管理者 |
| 収集元の詳細（選手成績値・並び予想） | `kr_admin_v1/source_detail/days/{日}`（新設） | 管理者のみ |
| 全レース内部記録（ランク外・未採点を含む） | `kr_admin_v1/internal_daily/days/{日}` | 管理者のみ |

**要確認:** 招待者向けの選手表示を「車番・選手名・級班」まで残すか（推奨: 残す。買い目の理解に必要で、
成績値ではないため）、車番のみにするか。

## 3. 本番反映に必要な実装（承認後に着手、最小限）
1. 公開投影の分割: 招待者向け文書から選手成績値と並び予想を外し、管理者向け `source_detail` に保存。
2. 画面: 未ログイン時はログイン画面のみ表示。ログイン後、`kr_viewer` または `kr_admin` のときだけデータを読む。
   管理者モードの切り替えは既存どおり `kr_admin` のみ。
3. 本番書き込み処理（kr-publisher、追記のみ・発走前のみ）。
4. 本番接続テストの更新: 匿名が全面拒否になるため、Rules 公開後の確認は管理者の検証用アカウント（招待者クレーム付き）で行う。

## 4. Firebase コンソールでの設定（招待制）
1. Authentication →「Sign-in method」: 「メール / パスワード」のみ有効。「匿名」が有効なら無効化。
2. Authentication →「設定」→「ユーザー アクション」: 「作成（サインアップ）を有効にする」のチェックを外す
   （利用者が自分でアカウントを作れないようにする）。
3. 招待: Authentication →「Users」→「ユーザーを追加」でメールと初期パスワードを登録し、Cloud Shell でクレームを付与:
   ```bash
   node -e "const a=require('firebase-admin');a.initializeApp({projectId:'analytics-57b49'});a.auth().getUserByEmail(process.argv[1]).then(u=>a.auth().setCustomUserClaims(u.uid,{...(u.customClaims||{}),kr_viewer:true})).then(()=>console.log('done'))" 招待者のメールアドレス
   ```
4. 取り消し: 同じ画面でアカウントを「無効にする」、必要ならクレームから `kr_viewer` を外す。

## 5. サービスアカウントを kr-publisher に切り替える手動操作
現状: Secrets の鍵は `firebase-adminsdk-fbsvc`（Firebase 既定の強い権限）。`FIREBASE_PROJECT_ID` には鍵 JSON が入っている。
こちらからは鍵一覧を読む権限がなく（403）、漏えいした鍵の所属と失効は確認できなかった。

### A. 漏えい鍵の所属と失効の確認（コンソール）
1. Google Cloud コンソール →「IAM と管理」→「サービス アカウント」→ 各アカウント →「鍵」タブ。
2. 作成日時が **2026-12-07 18:45（日本時間）より前** の鍵が残っていれば、漏えい鍵の可能性があるため削除。
   特に `firebase-adminsdk-fbsvc` を確認。残っている鍵は 12-07 18:56 以降に作成した新しい鍵だけのはずです。
3. 「ロギング」→「ログ エクスプローラ」で
   `protoPayload.methodName:"DeleteServiceAccountKey" AND timestamp>="2026-12-07T09:00:00Z"`
   を検索すると、削除した鍵の ID とアカウントが確認できます（鍵 ID の先頭 8 文字をお知らせください）。

### B. 推奨: Workload Identity 連携で kr-publisher に切り替え（鍵なし）
手順は `docs/security-2026-12-07-key-exposure.md` の「推奨」節。完了後に次を削除:
- `firebase-adminsdk-fbsvc` の利用者作成の鍵（Firebase 既定のアカウント自体は削除しない）
- Secrets `FIREBASE_SERVICE_ACCOUNT_JSON` と `FIREBASE_PROJECT_ID`

### C. Workload Identity を使わない場合（暫定）
1. `kr-publisher` →「鍵」→ JSON 鍵を作成。
2. Secrets: `FIREBASE_SERVICE_ACCOUNT_JSON` に kr-publisher の JSON、`FIREBASE_PROJECT_ID` に `analytics-57b49` のみ。
3. `firebase-adminsdk-fbsvc` の利用者作成の鍵を削除し、ダウンロードした JSON を端末から削除。
