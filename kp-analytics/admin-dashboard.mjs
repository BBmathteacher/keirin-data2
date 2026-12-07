import {escape, time} from "./daily.mjs";

const namespace = "kr_admin_v1";
const kinds = ["corrections", "policies"];
const stages = [
  ["collect", "収集"], ["validate", "検証"], ["score", "採点"], ["publish", "公開"],
  ["results", "結果取得"], ["statistics", "統計更新"],
];
const states = {pending: "待機", running: "実行中", success: "成功", failed: "失敗", blocked: "保留",
  connected: "接続済み", disconnected: "未接続"};
const quality = {missing: "欠損", duplicate: "重複", unlinked: "照合不能", unscored: "未採点"};
const errors = {timeout: "タイムアウト", permission: "権限エラー", invalid: "検証エラー", unavailable: "データ未取得"};
const displayTime = input => input == null ? "未取得" : time(input);
const label = value => typeof value === "string" && /^[a-zA-Z0-9._/-]{1,80}$/.test(value) ? escape(value) : "未取得";
const numeric = value => Number.isFinite(value) ? escape(value) : "未取得";
const state = value => Object.hasOwn(states, value) ? states[value] : "未取得";
const items = value => Array.isArray(value) ? value : [];
const lookup = (labels, key) => Object.hasOwn(labels, key) ? labels[key] : "未確認";
const panel = (title, body) => '<section class="panel admin-panel"><h2>' + title + '</h2>' + body + '</section>';
const table = (headers, rows) => '<div class="tablewrap"><table><thead><tr>' + headers.map(header =>
  '<th scope="col">' + header + '</th>').join("") + '</tr></thead><tbody>' + rows.map(row =>
    '<tr>' + row.map(value => '<td>' + value + '</td>').join("") + '</tr>').join("") + '</tbody></table></div>';

export async function readAdmin(db, sdk, solo = false) {
  const {doc, collection, getDocFromServer, getDocsFromServer, query, orderBy, limit} = sdk;
  const ops = await getDocFromServer(doc(db, namespace, "operations"));
  const ledgers = await Promise.all(kinds.map(async kind => {
    const proposals = await getDocsFromServer(query(collection(db, namespace, kind, "proposals"),
      orderBy("submitted_at", "desc"), limit(50)));
    return [kind, await Promise.all(proposals.docs.map(async document => {
      const approval = await getDocFromServer(doc(db, namespace, kind, "approvals", document.id));
      const exception = solo && !approval.exists()
        ? await getDocFromServer(doc(db, namespace, kind, "solo_approvals", document.id)) : null;
      return {...document.data(), id: document.id,
        approval: approval.exists() ? approval.data() : exception?.exists() ? exception.data() : null};
    }))];
  }));
  return {operations: ops.exists() ? ops.data() : null, ledgers: Object.fromEntries(ledgers)};
}

export async function registerAdmin(db, sdk, user, kind, values) {
  if (!kinds.includes(kind) || !user?.uid) throw Error("invalid user or ledger");
  const {series, evidence_sha256} = values;
  const version = Number(values.version);
  if (!series || !Number.isInteger(version) || version < 1 || version > 999) throw Error("invalid version");
  const proposal = {series, version, evidence_sha256, submitted_by: user.uid, submitted_at: sdk.serverTimestamp()};
  if (kind === "corrections") proposal.previous_sha256 = values.previous_sha256;
  else proposal.stakes = Object.fromEntries(["wide", "quinella", "exacta"].map(key => [key, Number(values[key])]));
  await sdk.setDoc(sdk.doc(db, namespace, kind, "proposals", series + "--" + version), proposal);
}

export async function approveAdmin(db, sdk, user, kind, id) {
  if (!kinds.includes(kind) || !user?.uid || !/^[a-zA-Z0-9_-]{1,46}--\d{1,3}$/.test(id)) throw Error("invalid approval identity");
  await sdk.setDoc(sdk.doc(db, namespace, kind, "approvals", id),
    {approved_by: user.uid, approved_at: sdk.serverTimestamp()});
}

export async function soloPreview(db, sdk, user, kind, id) {
  if (!kinds.includes(kind) || !user?.uid || !/^[a-zA-Z0-9_-]{1,46}--\d{1,3}$/.test(id)) throw Error("invalid request");
  const [permit, request] = await Promise.all(["solo_permits", "proposals"].map(path =>
    sdk.getDocFromServer(sdk.doc(db, namespace, kind, path, id))));
  if (!permit.exists() || !request.exists()) throw Error("missing permit");
  const {enabled, uid, expires_at} = permit.data();
  const proposal = request.data();
  const expiry = typeof expires_at?.toMillis === "function" ? expires_at.toMillis() : Date.parse(expires_at);
  if (enabled !== true || uid !== user.uid || !(expiry > Date.now())
      || proposal.submitted_by !== user.uid) throw Error("ineligible permit");
  return {kind, id, proposal, phrase: "SOLO_EMULATOR " + kind + "/" + id};
}

export async function approveSolo(db, sdk, user, preview, reason, confirmation, authTime) {
  if (confirmation !== preview.phrase || !["single_admin_rehearsal", "continuity_drill"].includes(reason)
      || !Number.isInteger(authTime)) throw Error("confirmation required");
  await sdk.setDoc(sdk.doc(db, namespace, preview.kind, "solo_approvals", preview.id), {
    approved_by: user.uid, approved_at: sdk.serverTimestamp(), reason, confirmation,
    proposal_sha256: preview.proposal.evidence_sha256,
    previous_sha256: preview.proposal.previous_sha256 ?? null,
    auth_time: authTime, mode: "solo_rehearsal",
  });
}

function ledger(kind, entries, uid, solo) {
  const title = kind === "corrections" ? "結果訂正" : "仮想購入条件";
  const extra = kind === "corrections"
    ? '<label>直前版のSHA-256<input name="previous_sha256" required pattern="[a-f0-9]{64}"></label>'
    : [["wide", "ワイド"], ["quinella", "二車複"], ["exacta", "二車単"]].map(([id, caption]) =>
      '<label>' + caption + '（円）<input name="' + id + '" type="number" min="100" max="1000000" step="100" required></label>').join("");
  const form = '<form class="filters admin-register" data-ledger="' + kind + '">' +
    (kind === "corrections"
      ? '<label>開催日_場コード_R<input name="series" required placeholder="2026-11-30_28_06" pattern="[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}_[0-9]{2}"></label>'
      : '<label>系列ID<input name="series" required pattern="[a-z][a-z0-9_\\-]{0,39}"></label>') +
    '<label>版<input name="version" type="number" min="' + (kind === "corrections" ? 2 : 1) + '" max="999" required></label>' +
    '<label>承認対象資料のSHA-256<input name="evidence_sha256" required pattern="[a-f0-9]{64}"></label>' +
    extra + '<button class="plain" type="submit">申請を登録</button></form>';
  const rows = entries.map(entry => [
    label(entry.series), numeric(entry.version), displayTime(entry.submitted_at),
    entry.approval?.mode === "solo_rehearsal" ? "隔離自己承認済み" : entry.approval ? "承認済み" : "承認待ち",
    displayTime(entry.approval?.approved_at),
    kind === "policies" ? [entry.stakes?.wide, entry.stakes?.quinella, entry.stakes?.exacta].map(numeric).join(" / ") :
      (typeof entry.evidence_sha256 === "string" && /^[a-f0-9]{64}$/.test(entry.evidence_sha256)
        ? '<code>' + escape(entry.evidence_sha256.slice(0, 12)) + '</code>' : "未取得"),
    !entry.approval && entry.submitted_by !== uid && /^[a-zA-Z0-9_-]{1,46}--\d{1,3}$/.test(entry.id) ?
      '<button type="button" class="plain" data-admin-approve="' + escape(entry.id) + '" data-ledger="' + kind + '">承認</button>' :
      solo && !entry.approval && entry.submitted_by === uid && /^[a-zA-Z0-9_-]{1,46}--\d{1,3}$/.test(entry.id) ?
        '<button type="button" class="plain" data-admin-solo="' + escape(entry.id) +
        '" data-ledger="' + kind + '">例外承認を確認</button>' : "—",
  ]);
  return panel(title + "の登録・監査", '<p class="muted">最新50件。登録・承認は隔離環境のみ。公開反映は停止中。</p>' +
    form + table(["対象", "版", "登録日時", "状態", "承認日時", kind === "policies" ? "条件（ワイド / 二車複 / 二車単）" : "資料ハッシュ（冒頭）", "審査"], rows));
}

export function dashboard(status, data, uid, message, solo = false) {
  const header = '<h1>管理者ダッシュボード</h1><p class="notice">本番実行は無効です。</p>';
  if (status !== "ready") return header + '<p role="status" class="empty">' +
    ({disabled:"管理領域は未接続です。",loading:"管理データの取得中です。",denied:"管理領域の読取権限がありません。",
      failed:"管理データを取得できませんでした。"})[status] + '</p>';
  const ops = data.operations;
  const details = items(ops?.issues);
  const runs = stages.map(([id, caption]) => {
    const job = ops?.stages?.[id];
    return [caption, state(job?.status), numeric(job?.processed), numeric(job?.success), numeric(job?.failed),
      job && Number.isFinite(job.seconds) ? numeric(job.seconds) + " 秒" : "未取得"];
  });
  const list = (title, rows) => '<details class="admin-detail"><summary>' + title + '（' + rows.length + '件）</summary>' +
    (rows.length ? table(["参照", "処理", "発生日時", "再処理候補"], rows.map(row => [
      label(row.ref), lookup(Object.fromEntries(stages), row.stage), displayTime(row.at),
      row.retry === true ? "対象" : row.retry === false ? "対象外" : "未確認",
    ])) : '<p class="muted">' + (!Array.isArray(ops?.issues) ? "未取得" : "該当なし") + '</p>') + '</details>';
  return header + '<button type="button" class="plain" data-admin-refresh>更新</button>' +
    (message ? '<p role="status" class="notice">' + message + '</p>' : '') +
    panel("処理進捗", '<p class="muted">最終取得 ' + displayTime(ops?.updated_at) + '</p>' +
      table(["処理", "状態", "実行", "成功", "失敗", "所要時間"], runs)) +
    panel("データ品質・再処理対象", Object.entries(quality).map(([code,title]) => list(title, details.filter(row => row.kind === code))).join("") +
      list("再処理候補", details.filter(row => row.retry === true))) +
    panel("エラー履歴", Array.isArray(ops?.errors) ? table(["日時", "処理", "理由", "参照", "再処理候補"],
      ops.errors.map(row => [displayTime(row.at), lookup(Object.fromEntries(stages), row.stage), lookup(errors,row.code),
        label(row.ref), row.retry === true ? "対象" : row.retry === false ? "対象外" : "未確認"])) : "<p>未取得</p>") +
    panel("保存済みデータ", table(["領域", "件数", "容量 (B)", "増加量 (B)", "算出方法"], items(ops?.storage).map(row =>
      [label(row.area), numeric(row.count), numeric(row.bytes), numeric(row.growth_bytes),
       row.basis === "estimated" ? "推計" : row.basis === "measured" ? "実測" : "未取得"])) +
      (!Array.isArray(ops?.storage) ? "<p>未取得</p>" : "")) +
    panel("接続状況", table(["接続先", "状態"], [["Firestore Emulator", "接続済み"], ["本番Firebase", "保留"],
      ["採点モデル", state(ops?.connections?.scoring)], ["公開パイプライン", state(ops?.connections?.publication)]])) +
    ledger("corrections", data.ledgers.corrections, uid, solo) + ledger("policies", data.ledgers.policies, uid, solo);
}
