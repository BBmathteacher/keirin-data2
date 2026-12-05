# KR Analytics 1.6系 本番接続計画

**本番接続は保留。** 設定、Rules、認証、IAM、Firestoreデータ、公開環境に変更を加えていない。
設計の基点はPR #29の `5f03834`。今回の成果は公開・管理パスの境界、担当者の権限、承認後の手順の整理。

## 読み取り専用の調査結果

2026年12月5日JSTに現行Web設定とAPIのGET結果を確認。HTTPステータス・認可ドメインだけを取得し、本文・トークン・Web APIキーは記録していない。

| 対象 | 観測 | リリース前に残る確認 |
| --- | --- | --- |
| リポジトリのWeb設定上の参照先 | リポジトリで `analytics-57b49`。クライアントはFirestoreの `(default)` を使用 | 実公開URL・配信版がその設定と一致するかは未確認 |
| Auth公開プロジェクト情報 | 200。認可ドメインは `localhost`、`analytics-57b49.firebaseapp.com`、`analytics-57b49.web.app` | 実公開ドメイン、使用中の認証方式、正式アカウント、クレームと失効は未確認 |
| Firestore Rulesリリースの匿名 GET | 403 `PERMISSION_DENIED` | 現行ソース・ルールセットID・設定差分は認可済み主体で取得 |
| `kr_analytics_daily_v1/2026-12-05` 匿名 GET | 403 `PERMISSION_DENIED` | 正式日次の有無と公開可否は未確認 |
| `kr_analytics_results_v1/2026-12-05` 匿名 GET | 403 `PERMISSION_DENIED` | 結果の有無と公開可否は未確認 |
| `kr_admin_v1/operations` 匿名 GET | 403 `PERMISSION_DENIED` | 今回の対象パスの匿名GETが拒否されたことを確認。権限分離の網羅性と認可済み管理者の実読取は未確認 |
| 実効IAM・本番認証 | 未取得 | 権限棚卸しと実公開ホストでの認証試験は管理者承認が必要 |

公開・管理に関する一部のGETが拒否されたことは、文書が存在しないことや、別パス・別主体・別操作が拒否されることを意味しない。現在の管理画面はデモのローカル接続でのみ有効。Identity Toolkitのドメイン一覧から、本番認証が利用可能だと判断しない。

## 必要な権限と分離

| 担当 | 調査段階の権限 | 承認後の権限・統制 |
| --- | --- | --- |
| Rules閲覧者 | `firebaserules.releases.get`、`firebaserules.rulesets.get`。例は `roles/firebaserules.viewer` | 変更担当と分離。現行ルールセットIDと本文を記録 |
| IAM棚卸し担当 | プロジェクトポリシー読取の `resourcemanager.projects.getIamPolicy`。委任があれば担当サービスアカウントのポリシーも確認 | 既存アプリ・定期収集の実効権限を保持。権限付与の承認者と反映者を記録 |
| Auth閲覧・管理担当 | `firebaseauth.configs.get`、必要な範囲で `firebaseauth.users.get` | 方式や承認済みドメインの変更は `firebaseauth.configs.update`、管理クレームやセッション失効の管理は `firebaseauth.users.update` が必要な操作を個別に承認 |
| 公開文書の確認担当 | 指定文書の `datastore.entities.get`。広い一覧権限は不要 | 読取専用。公開文書の有無と内容の承認は別に扱う |
| Rules反映・復旧担当 | 通常は閲覧者と分離 | 既存リリースに対する `firebaserules.rulesets.create` と `firebaserules.releases.update` を用途に限って承認 |
| 公開投影サービス | 本番の割当は未確定 | 日次・確定結果に必要な `datastore.entities.get/create/update` を検討。用途別サービス主体とし、アプリ側で対象パスを固定。クライアントやCIに管理資格情報を渡さない |
| 既存収集、監査、審査 | 現行権限を棚卸し | 既存自動収集の扱いは変更しない。審査アカウントはRules・IAMの反映用サービスと分け、別担当者を指定 |

IAMの権限名は対象操作の候補。適用範囲、継承・条件、認証方法、実効権限は実プロジェクトで要確認。Firestore IAMだけでコレクション単位の隔離が成立すると見なさず、サービス認証、公開先固定、許可項目投影、監査を別に検証する。管理クレームはブラウザーの設定値から決めない。

## 承認後の最短手順

1. **現行を保存。** Firebase ConsoleのProject settings、Firestore DatabaseのRules、AuthenticationのSettings／Sign-in method、Google Cloud IAMを確認。API利用時は認可済みのOAuthで `GET ...firebaserules.googleapis.com/v1/projects/analytics-57b49/releases/cloud.firestore` を取得し、その `rulesetName` の `GET ...firebaserules.googleapis.com/v1/{rulesetName}` からRules本文を保存。実公開ホスト、配信SHA、現在の公開フラグ、公開済み文書、実効IAM、停止・復旧担当を記録する。認証情報は共有しない。
2. **隔離試験→判断。** [Rules統合案](PRODUCTION-RULES-INTEGRATION-1.6.md)を現行本文に適用した差分を別環境で検証し、既存収集・研究アクセス、匿名、管理、承認経路の差を確認。正式成果物の投影、H等の欠損方針、返還計算、結果訂正・仮想条件版と発効日、IAM、公開ホストを承認台帳に記録する。当日実データ不足や現行Rules未取得なら進めない。
3. **段階反映。** 独立した承認後にのみ、承認済み文書を非公開状態で検証し、合意したRules差分を適用して旧リリースIDを保管。専用の本番アダプターと承認済み公開設定を実配信ホストに反映する。匿名GET、一般・管理者認証、二者承認、既存自動収集の健全性を確認する。本番で書き込み拒否を検証するためのテスト書き込みは行わない。
4. **異常時は戻す。** 誤公開、管理認証障害、既存処理への影響、計算差異があれば公開側の反映処理・フラグを停止。保存した前のRulesセットを再指定し、公開UI・設定を既知の版へ戻す。必要な場合のみ認可済み管理者が追加権限を取消し・セッションを失効。その後、匿名拒否、既存収集、公開画面、管理ログインを再確認し、発生時刻・影響・担当を監査記録へ残す。既存証拠は削除せず、表示する訂正版・仮想条件版の選択は承認済みの復旧手順に従う。

本番の管理者が1名の場合は、結果訂正・仮想購入条件の申請まで運用可能とし、本番の承認・反映は別責任者を確保するまで停止する。単独承認は隔離検証の設計扱いで、正式採用には独立したユーザー承認が必要。自己承認を使わないことを前提に、技術的なFirebase接続と運用上の承認可否を分けて判断する。
