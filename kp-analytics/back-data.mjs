import {escape, time} from "./daily.mjs";
import {backDataSummary, dateRange, periodKey, policyReady, RANKS} from "./statistics.mjs";

const models = {
  challenge: "A級チャレンジ", a12_escape: "A級1・2班 逃げ", a12_makuri: "A級1・2班 捲り",
  a12_sashi: "A級1・2班 差し", s_escape: "S級 逃げ", s_makuri: "S級 捲り", s_sashi: "S級 差し",
};
const add = (day, count) => new Date(Date.parse(day + "T00:00:00Z") + count * 86400000).toISOString().slice(0, 10);

export function backPeriod(anchor, period, offset = 0) {
  if (period === "week") {
    const start = add(periodKey(anchor, period), 7 * offset);
    return {start, end: add(start, 6)};
  }
  const [year, month] = anchor.split("-").map(Number);
  const date = day => new Date(Date.UTC(year, month - 1 + offset + day, day ? 0 : 1)).toISOString().slice(0, 10);
  return {start: date(0), end: date(1)};
}

export function backDays(anchor, period, today) {
  const current = backPeriod(anchor, period), previous = backPeriod(anchor, period, -1);
  return dateRange(previous.start, current.end < today ? current.end : today);
}

const pct = value => Number.isFinite(value) ? value.toFixed(1) + "%" : "—";
const yen = value => value == null ? "—" : value.toLocaleString("ja-JP") + "円";
const delta = (now, before) => Number.isFinite(now) && Number.isFinite(before)
  ? (now > before ? "+" : "") + (now - before).toFixed(1) + " pt" : "—";
const names = {"ワイド": "ワイド", "2車複": "二車複"};

// Period header shared by the official view and the administrator's research view (research-stats.mjs).
// source: optional switch between the official and the research data (administrator only).
export function backControls(anchor, period, today, source = "") {
  const current = backPeriod(anchor, period);
  const label = period === "week" ? "週" : "月";
  return source +
    '<div class="back-controls"><div class="tabs" role="group" aria-label="集計期間">' +
    [["week","週間"],["month","月間"]].map(([key, text]) =>
      '<button type="button" data-back-period="' + key + '" aria-pressed="' + (key === period) + '">' + text + '</button>').join("") +
    '</div><div class="back-dates"><button type="button" class="plain" data-back-move="-1">前' + label +
    '</button><strong>' + current.start + ' 〜 ' + current.end + '</strong><button type="button" class="plain" data-back-move="1"' +
    (current.end >= today ? " disabled" : "") + '>翌' + label + '</button></div></div>';
}

export function backSourceSwitch(source) {
  return '<div class="tabs back-source" role="group" aria-label="データ区分">' +
    [["official", "正式運用"], ["research", "研究（事後取得）"]].map(([key, text]) =>
      '<button type="button" data-back-source="' + key + '" aria-pressed="' + (key === source) + '">' + text + '</button>').join("") +
    '</div>';
}

export function backDataView(state, anchor, period, facts, version, policy, updated, today, source = "") {
  const current = backPeriod(anchor, period), previous = backPeriod(anchor, period, -1);
  const label = period === "week" ? "週" : "月";
  const controls = backControls(anchor, period, today, source);
  const status = {disabled: "集計に必要なデータ接続は未設定です。", idle: "集計データを取得中",
    loading: "集計データを取得中", denied: "集計データの読み取り権限がありません。",
    missing: "集計データの形式を確認できません。", network: "集計データの通信エラーです。", failed: "集計データの取得に失敗しました。"};
  const shell = html => '<section class="panel back-panel">' + controls + html + '</section>';
  if (state !== "ready") return shell('<p class="empty" role="status">' + status[state] + '</p>' +
    (["failed","denied","missing","network"].includes(state) ? '<button class="plain" data-back-retry>再試行</button>' : ""));

  const versions = [...new Set(facts.filter(row => RANKS.includes(row.rank)).map(row => row.model_version).filter(Boolean))];
  const within = range => facts.filter(row => row.race_date >= range.start && row.race_date <= range.end);
  const now = backDataSummary(within(current), policy, version);
  const before = backDataSummary(within(previous), policy, version);
  const number = '<p class="muted">分母はワイド・二車複の判定済み券数です。対象レースはレース単位で数えます。返還券は購入額・払戻額から除外します。</p>';
  const versionControl = '<label class="race-order">採点バージョン<select data-back-version' + (!versions.length ? " disabled" : "") + '>' +
    (versions.length ? versions.sort((a,b) => b.localeCompare(a, "ja", {numeric:true})).map(item =>
      '<option' + (version === item ? ' selected' : '') + '>' + escape(item) + '</option>').join("") : '<option>データなし</option>') +
    '</select></label>';
  const stats = (row, prior) => '<article class="back-card rank-' + row.rank.toLowerCase() + '"><h2>' + row.rank + '</h2>' +
    '<div class="back-rates"><div>的中率<strong>' + pct(row.hitRate) + '</strong></div><div>回収率<strong>' +
    pct(row.returnRate) + '</strong></div></div><p class="muted">前' + label + '比　的中率 ' +
    delta(row.hitRate, prior.hitRate) + ' ／ 回収率 ' + delta(row.returnRate, prior.returnRate) + '</p>' +
    '<details><summary>集計内訳</summary><dl class="back-counts">' + [["対象レース数",row.races],["判定済み券数",row.eligible],["的中券数",row.hits],
      ["仮想購入金額",yen(row.wager)],["払戻金額",yen(row.returned)],
      ["収支",yen(row.wager == null ? null : row.returned - row.wager)]].map(([key,value]) =>
      '<div><dt>' + key + '</dt><dd>' + value + '</dd></div>').join("") + '</dl></details>' +
    '<details><summary>券種別成績</summary>' + row.tickets.map(ticket =>
      '<p><strong>' + names[ticket.kind] + '</strong>　' + ticket.hits + ' / ' + ticket.eligible +
      '券 ｜ 的中率 ' + pct(ticket.hitRate) + ' ｜ 回収率 ' + pct(ticket.returnRate) + '</p>').join("") + '</details></article>';
  const modelRows = Object.entries(models).map(([id,name]) => {
    const measure = now.models[id];
    return '<tr><th scope="row">' + name + '</th><td>' + (measure?.races ?? 0) + '</td><td>' +
      (measure?.hits ?? 0) + ' / ' + (measure?.eligible ?? 0) + '</td><td>' + pct(measure?.hitRate) +
      '</td><td>' + pct(measure?.returnRate) + '</td></tr>';
  }).join("");
  const meta = '<details class="compact-filter"><summary>集計設定・更新情報</summary>' + versionControl + number + '<p class="muted">データ更新日時 ' + (updated ? time(updated) : "未取得") + '</p></details>';
  if (now.ranks.every(row => !row.races)) return shell(meta + '<p class="empty" role="status">この期間の対象データなし</p>');
  return shell(meta +
    (current.end > today ? '<p class="muted">進行中の期間は ' + today + ' までのデータを表示します。</p>' : '') +
    (!policyReady(policy) ? '<p class="muted">承認済みの仮想購入条件・版・適用開始日を確認できないため、金額と回収率は集計保留です。</p>' : '') +
    
    '<div class="back-cards">' + now.ranks.flatMap((row,index) => row.races ? [stats(row,before.ranks[index])] : []).join("") + '</div>' +
    '<h2>採用モデル別成績</h2><div class="tablewrap"><table><thead><tr><th>モデル</th><th>対象レース数</th>' +
    '<th>的中 / 判定済み券数</th><th>的中率</th><th>回収率</th></tr></thead><tbody>' + modelRows + '</tbody></table></div>');
}
