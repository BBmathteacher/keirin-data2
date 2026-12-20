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
  return {operations: ops.exists() ? operations(ops.data()) : null, ledgers: Object.fromEntries(ledgers)};
}

// Production run records (daily_ops.operations) are stored as JSON text with its digest; the isolated
// Emulator rehearsal stores plain fields. A record that cannot be read is shown as unreadable.
export function operations(data) {
  if (typeof data?.payload !== "string") return data;
  try {
    const payload = JSON.parse(data.payload);
    return payload?.schema === "operations_v1" && Array.isArray(payload.runs) ? payload : {schema: "unreadable"};
  } catch {
    return {schema: "unreadable"};
  }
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

function ledger(kind, entries, uid, solo, writable = true) {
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
    !writable ? "—" : !entry.approval && entry.submitted_by !== uid && /^[a-zA-Z0-9_-]{1,46}--\d{1,3}$/.test(entry.id) ?
      '<button type="button" class="plain" data-admin-approve="' + escape(entry.id) + '" data-ledger="' + kind + '">承認</button>' :
      solo && !entry.approval && entry.submitted_by === uid && /^[a-zA-Z0-9_-]{1,46}--\d{1,3}$/.test(entry.id) ?
        '<button type="button" class="plain" data-admin-solo="' + escape(entry.id) +
        '" data-ledger="' + kind + '">例外承認を確認</button>' : "—",
  ]);
  return panel(title + "の登録・監査", '<p class="muted">最新50件。登録・承認は隔離環境のみ。公開反映は停止中。</p>' +
    (writable ? form : '<p class="muted">本番では閲覧のみです。</p>') + table(["対象", "版", "登録日時", "状態", "承認日時", kind === "policies" ? "条件（ワイド / 二車複 / 二車単）" : "資料ハッシュ（冒頭）", "審査"], rows));
}

export function dashboard(status, data, uid, message, solo = false, writable = true) {
  if (status === "ready" && !data.operations?.stages) return productionDashboard(data, uid, message, solo, writable);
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

// ---- Production run records (kr_admin_v1/operations, written by the daily-operations workflow) ----

const runLabels = {morning: "朝（モーニング・デイ）", noon: "昼（ナイター・ミッドナイト）", night: "夜（結果取得）",
  monthly: "月次バンク補正更新", backfill: "過去データ補完", manual: "手動"};
// Daily runs (kr-daily-ops.yml) and bank runs (kr-v30-bank-monthly.yml) have their own schedule variable.
const isBank = run => run?.mode === "bank_build" || run?.mode === "bank_backfill";
const runStates = {ok: "成功", partial: "一部欠損", failed: "失敗", skipped: "未実行（入力なし）",
  awaiting_approval: "承認待ち", success: "成功", failure: "失敗", cancelled: "中止"};
const firebaseStates = {connected: "接続済み", failed: "接続失敗", not_attempted: "未実行", ok: "成功",
  unavailable: "取得失敗"};
const stageNames = {"collect": "収集", "prerace/normalize": "正規化", "prerace/annotate": "注記", "prerace/freeze": "凍結",
  "prerace/score": "採点", "prerace/review_draft": "採点結果整理", "auto/auto_approve": "自動承認",
  "auto/adapt": "公開形式変換", "auto/sign": "署名", "auto/publish_production": "承認済みデータ保存",
  "auto/publish_dry_run": "承認済みデータ確認", "internal/internal_production": "内部データ保存",
  "internal/internal_dry_run": "内部データ確認", "internal/source_detail_production": "選手詳細・ライン保存",
  "internal/source_detail_dry_run": "選手詳細・ライン確認", "settle/normalize": "結果正規化",
  "settle/export": "結果整形", "settle/results_production": "結果保存", "settle/results_dry_run": "結果確認",
  "bank_versions_read": "月次バンク補正の読取", "workflow": "ワークフロー"};
const errorKinds = {stage_failed: "処理失敗", stage_partial: "一部欠損", missing_input: "入力データなし",
  firestore_read: "Firestore読取失敗", workflow_failure: "ワークフロー失敗", workflow_cancelled: "ワークフロー中止"};
const RUN_RANKS = ["SS", "S", "A", "B", "ランク外"];
const pick = (labels, key) => Object.hasOwn(labels, key) ? labels[key] : label(key);
const duration = value => Number.isFinite(value) ? escape(value) + " 秒" : "未取得";
const percent = value => Number.isFinite(value) ? escape((value * 100).toFixed(1)) + "%" : "未取得";
const day = value => typeof value === "string" && /^\d{4}-\d{2}(-\d{2})?$/.test(value) ? escape(value) : "未取得";
const runId = run => typeof run?.actions_run === "string" && /^\d{1,20}$/.test(run.actions_run)
  ? '<a href="https://github.com/BBmathteacher/keirin-data2/actions/runs/' + run.actions_run + '" rel="noopener">' +
    run.actions_run + '</a>' : "未取得";
const sum = (run, key) => {
  const areas = run?.storage && typeof run.storage === "object" ? Object.values(run.storage) : null;
  const bank = run?.bank && Number.isFinite(run.bank[key]) ? run.bank[key] : 0;
  if (!areas && !run?.bank) return "未取得";
  return numeric((areas ?? []).reduce((total, area) => total + (Number.isFinite(area?.[key]) ? area[key] : 0), 0) + bank);
};
const runsOf = ops => ops?.schema === "operations_v1" ? items(ops.runs) : [];

// Latest run of each label (朝・昼・夜, and 手動 when there is one).
export function latestRuns(ops) {
  const latest = {};
  for (const run of runsOf(ops)) if (Object.hasOwn(runLabels, run?.label) && !latest[run.label]) latest[run.label] = run;
  return Object.keys(runLabels).filter(key => latest[key]).map(key => latest[key]);
}

// The variable state as the latest run of each workflow recorded it (the browser never reads repository settings).
function scheduleState(ops, bank) {
  const run = runsOf(ops).find(item => isBank(item) === bank);
  return typeof run?.schedule_enabled === "boolean" ? (run.schedule_enabled ? "有効" : "無効") +
    "（" + displayTime(run.finished_at) + " の実行時点）" : "未取得";
}
function scheduleText(ops) {
  return "自動スケジュール：日次 " + scheduleState(ops, false) + " ／ 月次 " + scheduleState(ops, true);
}

function runBadge(status) {
  const tone = status === "ok" || status === "success" ? "good"
    : ["failure","failed","cancelled"].includes(status) ? "bad"
      : status === "partial" || status === "awaiting_approval" ? "waiting" : "neutral";
  return '<span class="run-badge run-' + tone + '">' + pick(runStates, status) + '</span>';
}

function metricsTable(runs) {
  const cell = (run, value) => value;
  const rows = [
    ["対象日", run => day(run.target_date)],
    ["実行結果", run => runBadge(run.result)],
    ["開始", run => displayTime(run.started_at)], ["終了", run => displayTime(run.finished_at)],
    ["所要時間", run => duration(run.seconds)],
    ["収集対象レース数", run => numeric(run.collection?.target_races)],
    ["収集成功数", run => numeric(run.collection?.saved)], ["収集失敗数", run => numeric(run.collection?.failed)],
    ["取得成功率", run => percent(run.collection?.success_rate)],
    ["採点数", run => run.scoring ? numeric(run.scoring.scored) : "対象外"],
    ["未採点数", run => run.scoring ? numeric(run.scoring.unscored) : "対象外"],
    ...RUN_RANKS.map(rank => ["ランク別 " + rank, run => run.scoring ? numeric(run.scoring.ranks?.[rank]) : "対象外"]),
    ["発走済み除外数", run => numeric(run.collection?.skipped_started)],
    ["確定結果（保存対象）", run => run.results ? numeric(run.results.races) : "対象外"],
    ["補完・集計日数", run => run.bank ? numeric(run.bank.days) : "対象外"],
    ["月次版の作成", run => run.bank?.build ? label(run.bank.build.build) + "（" + label(run.bank.build.stored) + "）" : "対象外"],
    ["Firebase保存件数", run => sum(run, "saved")],
    ["重複防止スキップ件数", run => sum(run, "skipped_duplicate")],
    ["予定時刻", run => run.scheduled_for ? displayTime(run.scheduled_for) : "手動"],
    ["Actions実行ID", run => runId(run)],
    ["エラー件数", run => numeric(items(run.errors).length)],
  ];
  return table(["指標", ...runs.map(run => pick(runLabels, run.label))],
    rows.map(([name, value]) => [name, ...runs.map(run => cell(run, value(run)))]));
}

export function stagesTable(run) {
  return table(["処理", "状態", "開始", "終了", "所要時間"], items(run?.stages).map(stage => [
    pick(stageNames, stage.stage), runBadge(stage.state), displayTime(stage.started_at ?? null),
    displayTime(stage.finished_at ?? null), duration(stage.seconds)]));
}

export function historyTable(ops, limit = 30) {
  return table(["区分", "対象日", "予定時刻", "開始", "終了", "所要時間", "結果", "保存", "スキップ", "エラー", "実行ID"],
    runsOf(ops).slice(0, limit).map(run => [
    pick(runLabels, run.label), day(run.target_date), run.scheduled_for ? displayTime(run.scheduled_for) : "手動",
    displayTime(run.started_at), displayTime(run.finished_at), duration(run.seconds), runBadge(run.result),
    sum(run, "saved"), sum(run, "skipped_duplicate"),
    items(run.errors).length ? items(run.errors).map(e => pick(errorKinds, e.kind)).join("、") : "なし", runId(run)]));
}

function errorsTable(ops) {
  const rows = runsOf(ops).flatMap(run => items(run.errors).map(error => [displayTime(run.started_at),
    pick(runLabels, run.label), pick(stageNames, error.stage), pick(runStates, error.state), pick(errorKinds, error.kind)]));
  return rows.length ? table(["実行開始", "区分", "処理", "状態", "内容"], rows) : '<p class="muted">該当なし</p>';
}

export function versionsOf(ops) {
  const run = runsOf(ops).find(run => run.mode === "prerace" && run.versions) ?? runsOf(ops)[0];
  const used = run?.versions?.bank_used;
  return {
    scoring: typeof run?.versions?.scoring === "string" ? "Ver." + label(run.versions.scoring) : "未取得",
    bank: used && typeof used === "object" && Object.keys(used).length
      ? Object.entries(used).map(([name, n]) => (name === "unavailable" ? "未取得" : label(name)) + "（" + numeric(n) + "件）").join("、")
      : "未取得",
    available: Array.isArray(run?.versions?.bank_available) && run.versions.bank_available.length
      ? run.versions.bank_available.map(label).join("、") : "未取得",
  };
}

function connectionRows(ops) {
  const run = runsOf(ops)[0];
  const versions = versionsOf(ops);
  return [["Firebase（管理画面の読取）", "接続済み"],
    ["Firebase（最新実行の書込）", run ? pick(firebaseStates, run.firebase?.status) : "未取得"],
    ["月次バンク補正の読取（最新実行）", run ? pick(firebaseStates, run.firebase?.bank_versions_read) : "未取得"],
    ["自動スケジュール（日次）", scheduleState(ops, false)], ["自動スケジュール（月次）", scheduleState(ops, true)],
    ["採点バージョン", versions.scoring], ["バンク補正バージョン（使用）", versions.bank],
    ["バンク補正バージョン（取得済み）", versions.available]];
}

const disclosure = (title, html) => '<details class="panel admin-disclosure"><summary>'+title+'</summary>'+html+'</details>';

function health(state, unreadable) {
  if (["ok","success","connected"].includes(state)) return ["good","正常"];
  if (["running","in_progress"].includes(state)) return ["waiting","処理中"];
  if (["failed","failure","partial","cancelled","unavailable"].includes(state)) return ["bad","異常"];
  if (state === "skipped" || state === "not_attempted" || (!state && !unreadable)) return ["neutral","未実行"];
  return ["neutral","未確認"];
}

function productionDashboard(data, uid, message, solo, writable) {
  const ops = data.operations;
  const runs = runsOf(ops);
  const unreadable = ops?.schema !== "operations_v1";
  const pre = runs.find(run=>run.mode === "prerace");
  const settled = runs.find(run=>run.mode === "results");
  const stage = (run, path) => items(run?.stages).find(item=>item.stage===path)?.state;
  const parts = [
    ["データ収集", stage(pre,"collect") ?? (pre?.collection ? pre.result : null), pre],
    ["スコアリング", stage(pre,"prerace/score"), pre],
    ["結果収集", stage(settled,"collect") ?? settled?.result, settled],
    ["統計集計", runs.find(run=>stage(run,"statistics")) ? stage(runs.find(run=>stage(run,"statistics")),"statistics") : "unknown", null],
    ["データベース", runs.find(run=>run.firebase?.status)?.firebase?.status ?? "unknown", null],
  ];
  const overview = '<div class="health-grid">'+parts.map(([title,state,run])=>{
    const [tone,caption]=health(state,unreadable);
    return '<div class="health-item"><strong>'+title+'</strong><span class="run-badge run-'+tone+'">'+caption+'</span>'+
      (run ? '<small>'+displayTime(run.finished_at)+'</small>' : '')+'</div>';
  }).join("")+'</div>';
  return '<section class="panel"><div class="admin-heading"><h1>運用状況</h1>'+
    '<button type="button" class="plain" data-admin-refresh>更新</button></div>'+overview+'</section>'+
    (message ? '<p role="status" class="notice">' + message + '</p>' : '') +
    (ops && unreadable ? '<p role="status" class="notice">実行記録を読み取れません。</p>' : '') +
    disclosure("次回予定・接続状況", '<p>'+scheduleText(ops)+'</p>'+
      '<p class="muted">設定上の時刻（JST）。実際の起動時刻は実行履歴で確認できます。</p>'+
      '<ul>'+scheduleRows.map(([,caption])=>'<li>'+caption+'</li>').join("")+'</ul>'+
      table(["接続先","状態"],connectionRows(ops)))+
    disclosure("処理件数・所要時間",'<p class="muted">最終更新 '+displayTime(ops?.updated_at ?? null)+'</p>'+
      (runs.length ? metricsTable(latestRuns(ops))+stagesTable(runs[0]) : '<p class="muted">実行記録なし</p>'))+
    disclosure("実行履歴・エラー履歴",runs.length ? historyTable(ops)+errorsTable(ops) : '<p class="muted">実行記録なし</p>')+
    disclosure("結果訂正・仮想購入条件", ledger("corrections", data.ledgers.corrections, uid, solo, writable)+
      ledger("policies", data.ledgers.policies, uid, solo, writable));
}

// Page layout shared with the other pages of index.html (title, notice, two panels and a wide panel).
const page = (title, notice, a, b, c) => '<div class="page"><h1>' + title + '</h1><div class="notice">' + notice +
  '</div><div class="grid">' + a + b + '<div class="wide">' + c + '</div></div></div>';
const sitePanel = (title, body) => '<section class="panel"><h2>' + title + '</h2>' + body + '</section>';
const waiting = {disabled: "管理領域は未接続です。", loading: "管理データの取得中です。",
  denied: "管理領域の読取権限がありません。", failed: "管理データを取得できませんでした。"};
// Configured times (workflow cron, JST). GitHub Actions starts scheduled runs late; the actual times are in the history.
const scheduleRows = [["morning", "04:37 起動・06:20 収集開始 モーニング・デイ データ収集・採点"],
  ["noon", "11:17 起動・12:30 収集開始 ナイター・ミッドナイト データ収集・採点（13:00 公開目標）"], ["night", "01:00 結果取得・統計更新"],
  ["monthly", "毎月1日 09:17 月次バンク補正更新"], ["backfill", "手動 過去データ補完"]];

// タスク管理: the schedule with the latest run of each slot, the latest run's stages and the run history.
export function tasksView(status, data) {
  if (status !== "ready") return page("タスク管理", waiting[status] ?? waiting.failed, "", "", "");
  const ops = data.operations;
  const latest = Object.fromEntries(latestRuns(ops).map(run => [run.label, run]));
  const runs = runsOf(ops);
  const plan = scheduleRows.map(([key, caption]) => '<div class="task">' + (latest[key]?.result === "ok" ? "■" : "□") +
    ' <span>' + caption + '　<span class="muted">最終 ' + (latest[key] ? displayTime(latest[key].finished_at) + " " +
      pick(runStates, latest[key].result) : "実行記録なし") + '</span></span></div>').join("");
  return page("タスク管理", scheduleText(ops),
    sitePanel("処理予定", plan),
    sitePanel("実行状態（最新の実行）", runs.length ? stagesTable(runs[0]) : '<p class="muted">実行記録なし</p>'),
    sitePanel("実行履歴", runs.length ? historyTable(ops) : '<p class="muted">実行記録なし</p>'));
}

// システム設定: read-only view of the settings in force (changes are made in the repository, by approval).
export function settingsView(status, data, adminUid) {
  if (status !== "ready") return page("システム設定", waiting[status] ?? waiting.failed, "", "", "");
  const ops = data.operations;
  const versions = versionsOf(ops);
  const run = runsOf(ops)[0];
  return page("システム設定", "閲覧のみ。設定の変更は承認制です。",
    sitePanel("管理者設定", table(["項目", "状態"], [["管理者認証", "管理者（kr_admin）として認証済み"],
      ["管理者UID", typeof adminUid === "string" && adminUid ? '<code>' + label(adminUid) + '</code>' : "未取得"],
      ["Firebase（管理画面の読取）", "接続済み"]])),
    sitePanel("採点設定", table(["項目", "値"], [["採点バージョン", versions.scoring],
      ["バンク補正バージョン（使用）", versions.bank], ["バンク補正バージョン（取得済み）", versions.available]])),
    sitePanel("連携設定", table(["項目", "状態"], [
      ["自動スケジュール（日次 KR_DAILY_SCHEDULE_ENABLED）", scheduleState(ops, false)],
      ["自動スケジュール（月次 KR_V30_BANK_MONTHLY_ENABLED）", scheduleState(ops, true)],
      ["Firebase（最新実行の書込）", run ? pick(firebaseStates, run.firebase?.status) : "未取得"],
      ["月次バンク補正の読取", run ? pick(firebaseStates, run.firebase?.bank_versions_read) : "未取得"],
      ["最新の実行", run ? pick(runLabels, run.label) + " " + displayTime(run.finished_at) + " " + pick(runStates, run.result) : "未取得"]])));
}
