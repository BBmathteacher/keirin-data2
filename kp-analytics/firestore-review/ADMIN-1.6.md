# KR Analytics Ver.1.6 管理者機能

## 隔離構成とアクセス制御

管理画面は管理者モードの「データ管理」から開く。本番Web設定には機能フラグを追加していない。
ローカル画面で `adminEmulator: true`、Firebaseプロジェクト `demo-kr-analytics`、
ホスト `localhost` または `127.0.0.1` をすべて満たす場合だけ、Auth Emulator（9199）と
Firestore Emulator（8793）に接続する。本番実行ボタンや公開データを変更する操作は設けていない。

管理領域は `kr_admin_v1`。Firestore Rulesで認証済みかつ `kr_admin: true` のカスタムクレームを検証する。
既存の一般／管理者モード切替は表示上の制御。管理モードを離れるかセッションが変わると
表示データを破棄し、進行中の応答を画面へ反映しない。
本番の既存UIDによる画面ログインは維持する。管理用データの取得・登録は隔離構成でのみ有効。

| 保存先 | 用途 |
| --- | --- |
| `kr_admin_v1/operations` | 運用担当が取り込んだ工程状態、品質、エラー、保存容量、接続状態。クライアント書き込み不可 |
| `kr_admin_v1/corrections/proposals/{series}--{version}` | 結果訂正資料の参照ハッシュ、前版ハッシュ、申請主体、サーバー登録時刻 |
| `kr_admin_v1/policies/proposals/{series}--{version}` | 券種別の仮想購入条件と証跡ハッシュ、申請主体、サーバー登録時刻 |
| 各系列の `approvals/{id}` | 申請者と異なる認可済み審査主体と、サーバー承認時刻。申請・承認は追記専用 |

訂正系列IDはJST開催日・場コード・2桁R。訂正は版2から始め、初回は旧版の証跡ハッシュを参照する。
版3以降は承認済み前版が必須で、そのハッシュと一致することをサーバーで検証する。
旧版の結果文書と発走前採点は保持する。実結果本文の修正・承認後の公開反映はこの管理台帳から実行しない。
初回のハッシュと結果原本の突合は審査手順に残る。
仮想条件は版1から開始し、次版は前版の承認後に登録できる。条件の承認記録は統計に自動適用しない。
本番での反映には、別途承認された公開契約と適用開始日の管理が必要。

管理者向け実行レポートは、工程ごとに状態、実行・成功・失敗件数、所要秒を受け取る。
品質は欠損・重複・照合不能・未採点のコード、参照ID、日時、再処理候補を受け取る。
エラー理由は既知コードを表示。原文ログ、鍵、トークン、申請・承認者UIDは画面へ展開しない。
容量はバイト単位で実測・推計を区別。件数、時間や増加量の0を保持し、値なしは未取得。
本番監視データの取り込み経路は未接続。空の工程を成功・0件と表示しない。
審査画面の表示は各台帳の最新50申請。以前の監査レコードはFirestoreに保持される。

## 検証と手動試験

```sh
firebase emulators:exec --only firestore,auth --project demo-kr-analytics \
  --config firebase.admin-emulator.json \
  "python -m unittest -v emulator_test publisher_test results_test statistics_test admin_test"
```

隔離環境で実際のAuthログインを手動確認する場合、Auth Emulatorに審査者を2名作成し、
ローカルのFirebase Admin SDKを `FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1:9199`、
プロジェクト `demo-kr-analytics` に固定した上で、それぞれに `set_custom_user_claims(uid, {"kr_admin": True})` を設定する。
通常アカウントにはクレームを設定しない。SDK資格情報・本番アカウントは使用しない。
画面はテスト用Web設定で `adminEmulator: true` を設定し、ループバックのHTTP配信で開く。
今回の自動試験ではAuth Emulatorが発行したトークンで通常ユーザーと管理者の権限差を確認した。
ブラウザー試験は認証コールバックのテストアダプターを使い、Firestore Emulatorで申請・二者承認の実保存を確認した。
