import {escape, time} from "./daily.mjs";
import {backDataSummary, backTrend, dateRange, periodKey, policyReady, RANKS} from "./statistics.mjs";

import {modelNames as models} from "./race-display.mjs";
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

export function backDataView(state, anchor, period, facts, version, policy, updated, today, source = "", trend = {}) {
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
    row.tickets.map(ticket => { const previous = prior.tickets.find(t => t.kind === ticket.kind) ?? {}; return '<h3>' + names[ticket.kind] + '</h3><div class="back-rates"><div>的中率<strong>' + pct(ticket.hitRate) + '</strong></div><div>回収率<strong>' + pct(ticket.returnRate) + '</strong></div></div><p class="muted">前' + label + '比　的中率 ' + delta(ticket.hitRate, previous.hitRate) + ' ／ 回収率 ' + delta(ticket.returnRate, previous.returnRate) + '</p>'; }).join("") +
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
  const meta = '<details class="compact-filter" data-back-meta'+(trend.metaOpen?' open':'')+'><summary>集計設定・更新情報</summary>' + versionControl + number + '<p class="muted">データ更新日時 ' + (updated ? time(updated) : "未取得") + '</p></details>';
  const graph = chart(facts, backDays(anchor, period, today), policy, version, {period, ...trend});
  if (now.ranks.every(row => !row.races)) return shell(meta + '<p class="empty" role="status">この期間の対象データなし</p>' + (before.ranks.some(row=>row.races) ? graph : ''));
  return shell(meta + graph +
    (current.end > today ? '<p class="muted">進行中の期間は ' + today + ' までのデータを表示します。</p>' : '') +
    (!policyReady(policy) ? '<p class="muted">承認済みの仮想購入条件・版・適用開始日を確認できないため、金額と回収率は集計保留です。</p>' : '') +
    
    '<div class="back-cards">' + now.ranks.flatMap((row,index) => row.races ? [stats(row,before.ranks[index])] : []).join("") + '</div>' +
    '<h2>採用モデル別成績</h2><div class="tablewrap"><table><thead><tr><th>モデル</th><th>対象レース数</th>' +
    '<th>的中 / 判定済み券数</th><th>的中率</th><th>回収率</th></tr></thead><tbody>' + modelRows + '</tbody></table></div>');
}

const chartMetrics = {returned:["回収率",100,"%"],hit:["的中率",null,"%"],balance:["収支",0,"円"],count:["分析対象レース数",null,"件"]};

function chart(facts, days, policy, version, filters) {
  const metric = Object.hasOwn(chartMetrics, filters.metric) ? filters.metric : "returned";
  const [label,reference,unit] = chartMetrics[metric];
  const rows = backTrend(facts, days, policy, version, filters);
  const values = rows.map(row => row[metric]);
  const observed = values.filter(Number.isFinite);
  const select = (field, caption, choices, defaultValue = "") => '<label>'+caption+'<select data-trend="'+field+'">' +
    Object.entries(choices).map(([id,name]) => '<option value="'+escape(id)+'"'+
      ((filters[field] ?? defaultValue)===id?' selected':'')+'>'+escape(name)+'</option>').join("")+'</select></label>';
  const bank = {"":"全補正",negative:"減点",zero:"補正0点",positive:"加点",unknown:"未記録"};
  const controls = '<div class="trend-controls">'+
    select("metric","指標",Object.fromEntries(Object.entries(chartMetrics).map(([id,value])=>[id,value[0]])),"returned")+
    select("period","表示単位",{day:"日別",week:"週別",month:"月別"},"day")+
    '</div><details data-trend-filters'+(filters.expanded?' open':'')+'><summary>比較条件</summary><div class="trend-controls">'+
    select("rank","ランク",{"":"全ランク",SS:"SS",S:"S",A:"A",B:"B"})+
    select("model","モデル",{"":"全モデル",...models})+
    select("ticket","券種",{"":"ワイド・二車複",...names})+
    select("bank","適用されたバンク補正",bank)+'</div></details>';
  if (!observed.length) return '<section class="trend"><h2>成績の推移</h2>'+controls+'<p class="muted">グラフの対象データなし</p></section>';
  const min = Math.min(...observed, reference ?? Infinity), max = Math.max(...observed, reference ?? -Infinity);
  const x = index => 32 + 334 * (values.length===1 ? .5 : index/(values.length-1));
  const y = value => 115 - (max===min ? .5 : (value-min)/(max-min))*94;
  const lines = values.map((value,i) => {
    if (!Number.isFinite(value)) return "";
    const circle='<circle cx="'+x(i)+'" cy="'+y(value)+'" r="2.7"/>';
    return circle+(Number.isFinite(values[i-1]) ? '<path d="M'+x(i-1)+' '+y(values[i-1])+' L'+x(i)+' '+y(value)+'"/>' : "");
  }).join("");
  const base = reference == null ? "" : '<path class="trend-baseline" d="M32 '+y(reference)+' H366"/>'+
    '<text x="34" y="'+Math.max(y(reference)-4,10)+'">'+reference+unit+'</text>';
  const shown = value => Number.isFinite(value) ? value.toLocaleString("ja-JP",{maximumFractionDigits:1}) + unit : "—";
  return '<section class="trend"><h2>成績の推移</h2>'+controls+
    '<svg viewBox="0 0 380 136" role="img" aria-label="'+label+'の推移">'+base+lines+
    '<text x="32" y="132">'+rows[0].period+'</text><text x="366" y="132" text-anchor="end">'+rows.at(-1).period+'</text></svg>'+
    '<details><summary>数値一覧</summary><div class="tablewrap"><table><thead><tr><th>期間</th><th>'+label+
    '</th></tr></thead><tbody>'+rows.map(row=>'<tr><th scope="row">'+row.period+'</th><td>'+shown(row[metric])+
    '</td></tr>').join("")+'</tbody></table></div></details></section>';
}
