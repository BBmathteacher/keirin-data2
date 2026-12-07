# Firebase 本番準備手順（既存プロジェクト analytics-57b49）

対象: KR Analytics 本番公開（GitHub Pages `kp-analytics/` + Firestore）。
この手順は **確認と準備のみ** です。Rules の公開、本番書き込み、自動運用の有効化は、
手順 1〜3 の結果を共有いただき承認を得てから実施します。秘密情報（鍵の中身、パスワード）は
チャットに貼らず、「登録済み／未登録」「有効／無効」だけをお知らせください。

## 0. 現状（リポジトリから確認できた内容）

| 項目 | 状態 |
| --- | --- |
| Web 設定 `kp-analytics/auth-config.json` | projectId `analytics-57b49`、authDomain 設定済み、管理者 UID 1 件 |
| 公開分析表示 `publicAnalysisContract` | 未設定（本番公開時に `official_analysis_v1` を追加する必要あり。承認後に実施） |
| ログイン方式 | メールアドレス＋パスワード。管理者判定はカスタムクレーム `kr_admin == true` |
| ワークフローが参照する Secrets | `FIREBASE_PROJECT_ID`、`FIREBASE_SERVICE_ACCOUNT_JSON`（登録状況はこちらから確認不可） |
| 本番 Rules 草案 `firestore-review/firestore.rules` | 公開文書の匿名 get のみ。`updated_at` / `race_keys` を含む現行の公開文書形式と不一致 → STEP 6 で本番用に統合が必要 |

## 1. 現在の Rules のバックアップ（変更前に必須）

1. https://console.firebase.google.com/ → プロジェクト `analytics-57b49` を開く。
2. 左メニュー「構築」→「Firestore Database」→ 上部タブ「ルール」。
3. エディタの全文をコピーし、手元に `firestore-rules-backup-YYYYMMDD.txt` として保存。
4. 画面左の「ルール履歴」（時計アイコン）で最新版の公開日時をメモ。
5. **復元手順**: 同じ「ルール」タブで保存したテキストを貼り付け →「公開」。
   履歴から過去版を選んで内容をコピーし、貼り付け→公開でも戻せます。
6. Realtime Database / Storage を使っていれば、同様に各「ルール」タブの全文を保存。

お知らせいただく内容: 保存完了の有無、最終公開日時、Rules 内の `match` パス一覧（本文は不要）。

## 2. データのバックアップ設定

1. 左下「プラン」で Spark（無料）か Blaze（従量）かを確認。
2. Blaze の場合: Google Cloud コンソール（https://console.cloud.google.com/firestore ）→
   プロジェクト `analytics-57b49` →「Firestore」→「障害復旧（Disaster recovery）」で
   - 「ポイントインタイム リカバリ（PITR）」を有効化（7 日間の任意時点に復元可能）。
   - 「バックアップ」→「スケジュールを作成」→ 毎日、保持 14 日以上。
3. Spark の場合は自動バックアップが使えません。本番書き込み前に、
   公開用コレクション `kr_analytics_daily_v1` を手動で控える運用（Firestore 画面で件数確認）とし、
   公開文書は追記のみ・削除不可の設計で上書き事故を防ぎます。
4. **復元手順（Blaze）**: 「障害復旧」→ 対象バックアップ →「復元」→ 新しいデータベース名を指定
   （既存を上書きしない）。確認後に切り替え。

お知らせいただく内容: プラン種別、PITR 有効／無効、スケジュールバックアップの有無。

## 3. 権限の確認

### 3-1. IAM（Google Cloud コンソール →「IAM と管理」→「IAM」）
- プリンシパル一覧で「オーナー」「編集者」を持つアカウントを確認（人数と自分のアカウントの有無のみで可）。

### 3-2. 公開用サービスアカウント（最小権限）
1. 「IAM と管理」→「サービス アカウント」→「サービス アカウントを作成」。
   名前 `kr-publisher`、説明「KR Analytics 公開書き込み専用」。
2. ロールは **「Cloud Datastore ユーザー」（roles/datastore.user）だけ** を付与。オーナー／編集者は付与しない。
3. 作成後「鍵」→「鍵を追加」→「新しい鍵を作成」→ JSON。ダウンロードしたファイルは
   次の 3-3 で登録したら端末から削除してください（チャットには貼らない）。
   ※ 組織ポリシーで鍵作成が禁止されている場合はお知らせください（Workload Identity 連携に切り替えます）。
4. 注意: サービスアカウント（Admin SDK）の書き込みは Security Rules を通りません。
   追記のみ・発走後書き込み禁止はコード側（publish_official.py の検査）で守ります。

### 3-3. GitHub Secrets / Variables
GitHub → リポジトリ `keirin-data2` →「Settings」→「Secrets and variables」→「Actions」。
- Secrets タブ:
  - `FIREBASE_PROJECT_ID` = `analytics-57b49`
  - `FIREBASE_SERVICE_ACCOUNT_JSON` = 3-2 の JSON ファイルの中身全体
- Variables タブ（**現時点では作成しない、または `false` のまま**。承認後に私から依頼します）:
  - `KR_DAILY_SCHEDULE_ENABLED`（定時実行）
  - `KR_LIVE_SOURCE_APPROVED`（取得元の利用条件確認後のライブ取得）
  - `KR_BANK_MONTHLY_ENABLED`（月次バンク更新）

お知らせいただく内容: 各 Secret の登録済み／未登録（一覧に名前が出ているか）と、Variables の現在値。

### 3-4. Authentication
1. Firebase コンソール →「構築」→「Authentication」→「Sign-in method」。
   「メール / パスワード」が有効か確認。「匿名」は不要（公開文書は未ログインで読めます）。
2. 「設定」タブ →「承認済みドメイン」に `bbmathteacher.github.io` があるか確認。なければ「ドメインを追加」。
3. 「Users」タブで管理者アカウントの UID が `auth-config.json` の `adminUid`（`0gihq…5iF2`）と一致するか確認。

### 3-5. 管理者クレーム `kr_admin`
コンソール画面からは設定できないため、Google Cloud コンソール右上の「Cloud Shell」で実行します
（プロジェクトのオーナー権限で動きます）。

```bash
gcloud config set project analytics-57b49
```

```bash
mkdir -p ~/kr-claims && cd ~/kr-claims && npm init -y >/dev/null && npm install firebase-admin@12 >/dev/null
```

```bash
node -e "const a=require('firebase-admin');a.initializeApp({projectId:'analytics-57b49'});a.auth().getUser('0gihqOxtJFXww8fGcIxueDKW5iF2').then(u=>console.log('kr_admin =', (u.customClaims||{}).kr_admin===true))"
```

`kr_admin = false` の場合のみ、次で付与します（付与後は管理者アカウントで一度ログアウト→ログイン）。

```bash
node -e "const a=require('firebase-admin');a.initializeApp({projectId:'analytics-57b49'});a.auth().getUser('0gihqOxtJFXww8fGcIxueDKW5iF2').then(u=>a.auth().setCustomUserClaims(u.uid,{...(u.customClaims||{}),kr_admin:true})).then(()=>console.log('done'))"
```

お知らせいただく内容: 付与前の `kr_admin` の値と、付与を実行したかどうか。

## 4. 承認後に私が行う作業（参考）

1. 本番 Rules 案の作成（公開文書: 匿名 get のみ／管理者内部文書: `kr_admin` のみ get／書き込みは全て拒否し
   サービスアカウント経由に限定）→ Emulator で全テスト → 差分と復元手順を提示 → 承認後に公開手順をご案内。
2. 本番書き込みワークフロー（`kr-daily-ops` の公開段階）を Secrets で接続 → まず 1 日分を dry run → 承認後に本番。
3. `auth-config.json` に `publicAnalysisContract` を追加（main 統合・Pages デプロイは承認後）。
4. 定時実行の有効化（Variables の切り替え）は、ChatGPT 側タスクとの重複確認と承認後。
