// BACK DATA research view (administrator only). Aggregates of the retrospective research scoring, read from
// kr_admin_v1/research_stats/months/{YYYY-MM}. Never mixed with the official statistics (statistics.mjs):
// this module has its own reader and totals and shares only the page layout.
import {escape, time} from "./daily.mjs";
import {backPeriod} from "./back-data.mjs";

export const RESEARCH_FORMAT = "kr_research_backdata_v1";
export const RESEARCH_LABEL = "研究用・遡及採点（発走後取得）";
// timeline: time-consistent (only the bank versions available at the time). 100-0: retrospective sensitivity
// (the 2026-12 bank characteristics applied to every race; includes future information; reference only).
export const CONDITIONS = ["timeline", "100", "75", "50", "25", "0"];
const SENSITIVITY = ["100", "75", "50", "25", "0"];
const conditionName = c => c === "timeline" ? "時系列制約あり（当時利用可能なバンク版のみ）" :
  "事後感度分析 補正" + c + "%（未来情報を含む参考）";
const RANKS = ["SS", "S", "A", "B"];
const OUTSIDE = "ランク外";
const KINDS = ["ワイド", "2車複"];
const MODELS = {
  challenge: "A級チャレンジ", a12_escape: "A級1・2班 逃げ", a12_makuri: "A級1・2班 捲り",
  a12_sashi: "A級1・2班 差し", s_escape: "S級 逃げ", s_makuri: "S級 捲り", s_sashi: "S級 差し",
};
const PATH = ["kr_admin_v1", "research_stats", "months"];

async function digest(text) {
  const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(bytes)].map(b => b.toString(16).padStart(2, "0")).join("");
}

export function validResearch(document, month) {
  return Boolean(document) && document.schema_version === RESEARCH_FORMAT && document.label === RESEARCH_LABEL &&
    document.month === month && Array.isArray(document.rows) && Array.isArray(document.coverage) &&
    document.rows.every(row => Array.isArray(row) && row.length === 9 && CONDITIONS.includes(row[1]) &&
      [...RANKS, OUTSIDE].includes(row[2]) && KINDS.includes(row[4]) &&
      row.slice(5).every(n => Number.isSafeInteger(n) && n >= 0) && row[7] <= row[6]);
}

// {state: ready|empty|missing|denied|network|error, document?, savedAt?}
export async function readResearchMonth(db, month, {doc, getDocFromServer}) {
  try {
    const snapshot = await getDocFromServer(doc(db, ...PATH, month));
    if (!snapshot.exists()) return {state: "empty"};
    const data = snapshot.data();
    if (typeof data?.payload !== "string" || await digest(data.payload) !== data.sha256) return {state: "missing"};
    const document = JSON.parse(data.payload);
    return validResearch(document, month) ? {state: "ready", document, savedAt: data.saved_at ?? null}
      : {state: "missing"};
  } catch (error) {
    if (error.code === "permission-denied" || error.code === "unauthenticated") return {state: "denied"};
    if (["unavailable", "deadline-exceeded"].includes(error.code) || error instanceof TypeError) return {state: "network"};
    return {state: "error"};
  }
}

export function researchMonths(anchor, period) {
  const range = backPeriod(anchor, period);
  return [...new Set([range.start.slice(0, 7), range.end.slice(0, 7)])];
}

function measure() { return {races: 0, settled: 0, hits: 0, wager: 0, returned: 0, priced: true}; }

function add(target, row, stake) {
  target.settled += row[6];
  target.hits += row[7];
  if (stake == null) { target.priced = false; return; }
  target.wager += row[6] * stake;
  target.returned += row[8] * stake / 100;
}

function rates(m) {
  return {...m, hitRate: m.settled ? 100 * m.hits / m.settled : null,
    returnRate: m.priced && m.wager ? 100 * m.returned / m.wager : null,
    wager: m.priced ? m.wager : null, returned: m.priced ? m.returned : null};
}

// Totals of one condition and purchase within [start, end]. purchase: flat (100 yen per ticket) or policy
// (the approved rank stakes applied to past races as a reference; none for rank-outside races).
export function researchSummary(documents, range, condition, purchase) {
  const groups = new Map();
  const group = key => groups.get(key) ?? (groups.set(key, {all: measure(), "ワイド": measure(), "2車複": measure()}), groups.get(key));
  for (const document of documents) {
    for (const row of document.rows) {
      const [day, cond, rank, model, kind, races] = row;
      if (cond !== condition || day < range.start || day > range.end) continue;
      const stake = purchase === "flat" ? 100 : (document.stakes?.[rank] ?? null);
      // Models and the bank comparison are over SS-B, as in the official BACK DATA.
      const keys = rank === OUTSIDE ? ["rank:" + rank] : ["rank:" + rank, "model:" + model, "ranked"];
      for (const key of keys) {
        const g = group(key);
        if (kind === "ワイド") g.all.races += races;
        add(g.all, row, stake);
        add(g[kind], row, stake);
      }
    }
  }
  const out = key => {
    const g = groups.get(key) ?? {all: measure(), "ワイド": measure(), "2車複": measure()};
    return {...rates(g.all), races: g.all.races, tickets: KINDS.map(kind => ({kind, ...rates(g[kind])}))};
  };
  return {
    ranks: [...RANKS, OUTSIDE].map(rank => ({rank, ...out("rank:" + rank)})),
    ranked: out("ranked"),
    models: Object.fromEntries(Object.keys(MODELS).map(id => [id, out("model:" + id)])),
  };
}

export function researchCoverage(documents, range) {
  const t = {days: 0, races: 0, riders: 0, missing: 0, results: 0, scored: 0, eligible: 0};
  for (const document of documents) for (const row of document.coverage) {
    const [day, races, riders, , missing, results, scored, , , outside] = row;
    if (day < range.start || day > range.end) continue;
    t.days++; t.races += races; t.riders += riders; t.missing += missing; t.results += results;
    t.scored += scored; t.eligible += races - outside;
  }
  const pct = (a, b) => b ? 100 * a / b : null;
  return {...t, resultRate: pct(t.results, t.races), missingRate: pct(t.missing, t.races),
    scorableRate: pct(t.scored, t.races), scorableModelRate: pct(t.scored, t.eligible)};
}

const pct = value => Number.isFinite(value) ? value.toFixed(1) + "%" : "—";
const yen = value => value == null ? "—" : Math.round(value).toLocaleString("ja-JP") + "円";
const names = {"ワイド": "ワイド", "2車複": "二車複"};


export function researchView(state, anchor, period, documents, {condition = "timeline", purchase = "flat"} = {}, today, controls) {
  const range = backPeriod(anchor, period);
  const status = {idle: "研究データを取得中", loading: "研究データを取得中", denied: "研究データの読み取り権限がありません。",
    missing: "研究データの形式を確認できません。", network: "研究データの通信エラーです。", failed: "研究データの取得に失敗しました。"};
  const notice = '<p class="research-notice" role="note"><strong>研究データ（事後取得・遡及採点）</strong>　' +
    '出走表はすべて発走後に取得したもので、正式な事前採点ではありません。正式運用成績とは合算していません。</p>';
  const shell = html => '<section class="panel back-panel">' + controls + notice + html + '</section>';
  if (state !== "ready") return shell('<p class="empty" role="status">' + (status[state] ?? status.failed) + '</p>' +
    (["failed", "denied", "missing", "network"].includes(state) ? '<button class="plain" data-back-retry>再試行</button>' : ""));
  const within = documents.filter(d => d.coverage.some(r => r[0] >= range.start && r[0] <= range.end));
  const selects = '<div class="filters"><label>バンク補正<select data-research-condition>' +
    CONDITIONS.map(c => '<option value="' + c + '"' + (c === condition ? " selected" : "") + '>' + conditionName(c) + '</option>').join("") +
    '</select></label><label>購入条件<select data-research-purchase>' +
    [["flat", "100円均等"], ["policy", "現行条件（過去レースへ仮適用）"]].map(([k, t]) =>
      '<option value="' + k + '"' + (k === purchase ? " selected" : "") + '>' + t + '</option>').join("") + '</select></label></div>';
  if (!within.length) return shell(selects + '<p class="empty" role="status">この期間の研究データなし（研究データは2026年11月・12月）</p>');
  const now = researchSummary(within, range, condition, purchase);
  const cover = researchCoverage(within, range);
  const card = row => '<article class="back-card rank-' + (row.rank === OUTSIDE ? "outside" : row.rank.toLowerCase()) +
    '"><h2>' + escape(row.rank) + (row.rank === OUTSIDE ? "（参考）" : "") + '</h2>' + row.tickets.map(t => '<h3>' + names[t.kind] + '</h3><div class="back-rates"><div>的中率<strong>' + pct(t.hitRate) + '</strong></div><div>回収率<strong>' + pct(t.returnRate) + '</strong></div></div>').join("") +
    '<dl class="back-counts">' + [["対象レース数", row.races], ["判定済み券数", row.settled], ["的中券数", row.hits],
      ["仮想購入金額", yen(row.wager)], ["払戻金額", yen(row.returned)],
      ["収支", yen(row.wager == null ? null : row.returned - row.wager)]].map(([k, v]) =>
      '<div><dt>' + k + '</dt><dd>' + v + '</dd></div>').join("") + '</dl><details><summary>券種別成績</summary>' +
    row.tickets.map(t => '<p><strong>' + names[t.kind] + '</strong>　' + t.hits + ' / ' + t.settled + '券 ｜ 的中率 ' +
      pct(t.hitRate) + ' ｜ 回収率 ' + pct(t.returnRate) + '</p>').join("") + '</details></article>';
  const ticketCells = m => [m.tickets[0], m.tickets[1], m].map(t => '<td>' + pct(t.hitRate) + '</td><td>' + pct(t.returnRate) + '</td>').join("");
  const head = first => '<thead><tr><th rowspan="2">' + first + '</th><th rowspan="2">対象レース数</th><th colspan="2">ワイド</th>' +
    '<th colspan="2">二車複</th><th colspan="2">合算</th></tr><tr>' + '<th>的中率</th><th>回収率</th>'.repeat(3) + '</tr></thead>';
  const models = Object.entries(MODELS).map(([id, name]) => '<tr><th scope="row">' + name + '</th><td>' +
    now.models[id].races + '</td>' + ticketCells(now.models[id]) + '</tr>').join("");
  const bankRow = (c, name) => {
    const s = researchSummary(within, range, c, purchase).ranked;
    return '<tr' + (c === condition ? ' aria-current="true"' : '') + '><th scope="row">' + name + '</th><td>' + s.races + '</td>' + ticketCells(s) + '</tr>';
  };
  const banks = bankRow("timeline", "時系列制約あり") +
    '<tr><th scope="rowgroup" colspan="8">事後感度分析（未来情報を含む参考）</th></tr>' +
    SENSITIVITY.map(c => bankRow(c, "補正" + c + "%")).join("");
  const notes = [...new Set(within.flatMap(d => [d.notes?.timeline, d.notes?.sensitivity]).filter(Boolean))];
  const warning = condition === "timeline" ? "" : '<p class="research-notice" role="note"><strong>事後感度分析</strong>　' +
    '2026-12版のバンク特性を研究専用として全レースへ適用した参考値です。未来情報を含み、発走前に利用できた情報による成績ではありません。</p>';
  const updated = within.map(d => d.generated_at).filter(Boolean).sort().at(-1);
  return shell(selects + warning +
    '<p class="muted">' + conditionName(condition) + '・' + (purchase === "flat" ? "各券100円" : "現行のランク別購入額を過去レースへ仮適用した参考値") +
    '。分母はワイド・二車複の判定済み券数です。集計作成日時 ' + (updated ? time(updated) : "—") + '</p>' +
    '<h2>データ品質</h2><dl class="back-counts">' + [
      ["収集日数", cover.days + "日"], ["出走表（レース）", cover.races], ["確定結果の取得率", pct(cover.resultRate)],
      ["欠損率（項目欠損のあるレース）", pct(cover.missingRate)], ["採点可能率（全レース）", pct(cover.scorableRate)],
      ["採点可能率（7モデル対象レース）", pct(cover.scorableModelRate)]].map(([k, v]) =>
      '<div><dt>' + k + '</dt><dd>' + v + '</dd></div>').join("") + '</dl>' +
    '<div class="back-cards">' + now.ranks.map(card).join("") + '</div>' +
    '<h2>採用モデル別成績（SS〜B）</h2><div class="tablewrap"><table>' + head("モデル") + '<tbody>' + models + '</tbody></table></div>' +
    '<h2>バンク補正の比較（SS〜B合計）</h2><div class="tablewrap"><table>' + head("補正") + '<tbody>' + banks + '</tbody></table></div>' +
    notes.map(n => '<p class="muted">' + escape(n) + '</p>').join("") +
    '<p class="muted">' + escape(within[0].notes?.policy ?? "") + '</p>');
}
