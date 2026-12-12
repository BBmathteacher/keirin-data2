import {escape, officialScore, text, time} from "./daily.mjs";

const COLLECTION = "kr_analytics_results_v1";
const statuses = {final: "結果確定", pending: "未確定", cancelled: "開催中止", unlinked: "照合不能",
                  outside: "公開対象外"};
const outcomes = {hit: "的中", miss: "不的中", refund: "返還", unknown: "判定保留", cancelled: "開催中止"};
const places = {disqualified: "失格", withdrawn: "欠車", did_not_finish: "途中棄権・落車"};
const dimensions = [["venue", "開催場"], ["grade", "級班"], ["rank", "ランク"], ["model", "採用モデル"]];
const evaluated = new Set(["ワイド", "2車複", "2車単"]);
const key = race => race.venue_code + "/" + race.race_number;
const number = value => Number.isFinite(value) ? escape(value) : "欠損";

export async function readResults(app, day, {getFirestore, doc, getDocFromServer}, {revisionAware = false} = {}) {
  try {
    const result = await getDocFromServer(doc(getFirestore(app), COLLECTION, day));
    if (!result.exists()) return {state: "empty", races: []};
    const data = result.data();
    if (data?.schema_version !== "1" || data.race_date !== day ||
        data.publication_status !== "approved_official_results_v1" || !Array.isArray(data.races)) {
      return {state: "missing"};
    }
    const keys = new Set();
    for (const row of data.races) {
      if (!row || typeof row.venue_code !== "string" || !/^\d{2}$/.test(row.venue_code) ||
          !Number.isInteger(row.race_number) || row.race_number < 1 || row.race_number > 12 ||
          !["final", "cancelled"].includes(row.status) || (!revisionAware && keys.has(key(row))) ||
          !Array.isArray(row.places) || !Array.isArray(row.payouts) || !Array.isArray(row.complete_ticket_types)) {
        return {state: "missing"};
      }
      keys.add(key(row));
    }
    return {state: "ready", races: data.races, updatedAt: data.updated_at};
  } catch (error) {
    if (["permission-denied", "unauthenticated"].includes(error.code)) return {state: "denied"};
    return {state: "network"};
  }
}

function timestamp(value) {
  return typeof value?.toMillis === "function" ? value.toMillis() : Date.parse(value);
}

export function pair(cars, ordered) {
  if (!Array.isArray(cars) || cars.length !== 2 || cars[0] === cars[1] ||
      !cars.every(car => Number.isInteger(car) && car >= 1 && car <= 9)) return null;
  return (ordered ? cars : [...cars].sort()).join("/");
}

export function ticketOutcome(ticket, result, state) {
  if (state === "cancelled") return "cancelled";
  if (state !== "final" || !evaluated.has(ticket?.kind)) return "unknown";
  const ordered = ticket.kind === "2車単";
  const selected = pair(ticket.cars, ordered);
  if (!selected) return "unknown";
  const rows = result.payouts.filter(row => row.kind === ticket.kind);
  const matched = rows.filter(row => pair(row.cars, ordered) === selected);
  if (matched.length > 1) return "unknown";
  if (matched[0]?.status === "refund") return "refund";
  if (matched[0]?.status === "ok" && Number.isFinite(matched[0].yen)) return "hit";
  if (rows.some(row => row.status === "refund" && !pair(row.cars, ordered))) return "unknown";
  if (!ticket.cars.every(car => result.places.some(row => row.car_number === car &&
       ["placed", "disqualified", "did_not_finish"].includes(row.status)))) return "unknown";
  return result.complete_ticket_types.includes(ticket.kind) &&
    rows.some(row => row.status === "ok" && Number.isFinite(row.yen)) ? "miss" : "unknown";
}

// internal (administrators only): rows of the internal document for races that were not approved. They name
// the venue and carry the engine score, but they are never judged against results nor counted in statistics.
export function joinHistory(day, published, results, analysisEnabled, internal = []) {
  const combined = new Map();
  for (const race of internal) combined.set(key(race), {pre: race, internal: true});
  for (const pre of published) combined.set(key(pre), {pre});
  for (const result of results) combined.set(key(result), {...combined.get(key(result)), result});
  return [...combined].map(([id, {pre, result, internal: unapproved = false}]) => {
    const score = pre ? officialScore(pre) : null;
    const rawAnalysis = pre?.analysis;
    const analysis = analysisEnabled && score?.rank && ["1", "2", "3"].includes(rawAnalysis?.schema_version) &&
      rawAnalysis.publication_status === "approved_official_analysis_v1" ? rawAnalysis : null;
    const model = analysis?.model ?? null;
    const captured = timestamp(result?.captured_at);
    const start = timestamp(pre?.scheduled_start_at);
    const expectedCars = Array.isArray(analysis?.riders) ? analysis.riders.map(row => row.car_number) : [];
    const resultCars = result?.places.map(row => row.car_number) ?? [];
    const mismatchedCars = expectedCars.length > 0 && (expectedCars.length !== resultCars.length ||
      new Set(expectedCars).size !== expectedCars.length || new Set(resultCars).size !== resultCars.length ||
      !expectedCars.every(car => resultCars.includes(car)));
    const validScore = score?.state === "正式採点済み" && timestamp(pre.captured_at) <= timestamp(score.scoredAt) &&
      timestamp(score.scoredAt) < start;
    let state;
    if (result?.status === "cancelled") state = "cancelled";
    else if (!result) state = "pending";
    else if (result.status !== "final") state = "unlinked";
    else if (unapproved) state = "outside";
    else state = validScore && captured >= start && !mismatchedCars ? "final" : "unlinked";
    const tickets = Array.isArray(analysis?.tickets) ? analysis.tickets
      .filter(ticket => evaluated.has(ticket?.kind))
      .map(ticket => ({kind: ticket.kind, cars: Array.isArray(ticket.cars) ? [...ticket.cars] : [],
                      outcome: ticketOutcome(ticket, result, state)})) : [];
    return {day, id, pre, result, score, model, state, tickets, internal: unapproved};
  }).sort((a, b) => a.id.localeCompare(b.id, "ja", {numeric: true}));
}

export function statisticsFacts(rows) {
  return rows.flatMap(row => row.tickets.map((ticket, index) => {
    const week = new Date(row.day + "T00:00:00Z");
    week.setUTCDate(week.getUTCDate() - (week.getUTCDay() + 6) % 7);
    const rank = row.score?.rank ?? null;
    return {
      race_date: row.day, week_start: week.toISOString().slice(0, 10), month: row.day.slice(0, 7),
      race_key: row.id, rank, model_id: row.model?.name ?? null, model_version: row.model?.version ?? null,
      ticket_index: index, ticket_type: ticket.kind, outcome: ticket.outcome, result_state: row.state,
      aggregation_scope: ticket.kind === "2車単" ? "exacta_research"
        : ["SS", "S", "A", "B"].includes(rank) ? "overall_candidate" : "outside_overall",
    };
  }));
}

function modelLabel(row) {
  if (row.model) return row.model.name + " · " + row.model.version;
  return row.internal && typeof row.pre?.model_id === "string" ? row.pre.model_id : "";
}

function dimension(row, name) {
  if (name === "venue") return row.id.split("/")[0];
  if (name === "grade") return row.pre?.grade ?? "";
  if (name === "rank") return row.score?.rank ?? "";
  return modelLabel(row);
}

export function filterHistory(rows, filters) {
  return rows.filter(row => dimensions.every(([name]) => !filters[name] || filters[name] === dimension(row, name)));
}

const title = label => "<h4>" + label + "</h4>";
const list = (items, render, fallback = "データ未登録") => items.length
  ? '<ul class="race-list">' + items.map(item => "<li>" + render(item) + "</li>").join("") + "</ul>"
  : '<p class="muted">' + fallback + '</p>';
// 決まり手 is published for the top finishers only (netkeirin: 1着 and 2着). A missing winner's label is
// shown as 欠損; places without a published label show none.
const technique = item => typeof item.technique === "string" && item.technique ? "　決まり手 " + text(item.technique)
  : item.status === "placed" && item.place === 1 ? "　決まり手 欠損" : "";
const carsText = cars => cars?.length ? cars.map(number).join("－") : "対象未確認";

// An internal race the engine did not score has no rank or model by definition: it is labelled, not 欠損.
const unscoredLabel = row => row.internal && !row.score?.rank
  ? ({excluded: "採点対象外", unscored: "未採点", missing_data: "未採点（欠損）"})[row.pre?.scoring?.status] ?? null : null;

function renderHistoryRow(row) {
  const [venue, race] = row.id.split("/");
  const result = row.result;
  const resultBody = result ? title("確定着順・決まり手") + list([...result.places].sort((a, b) =>
    (a.place ?? 99) - (b.place ?? 99) || a.car_number - b.car_number), item =>
      "<strong>" + (item.status === "placed" ? number(item.place) + "着" : places[item.status] ?? "欠損") +
      "</strong>　" + number(item.car_number) + "番車" + technique(item)) +
    title("確定払戻金") + list(result.payouts, item => text(item.kind) + "　" + carsText(item.cars) +
      "　" + (item.status === "not_applicable" ? "未発売" :
        (item.status === "refund" ? "返還 " : "") + (Number.isFinite(item.yen) ? number(item.yen) + "円" : "欠損"))) : "";
  return '<details class="race-card history-race"><summary><strong>' +
    (row.pre ? text(row.pre.venue_name) : '場コード ' + venue) + " " + race + 'R</strong><span class="history-status">' +
    statuses[row.state] + '</span></summary><div class="history-info">' +
    '<p>級班 ' + text(row.pre?.grade) + ' ｜ ランク ' + (unscoredLabel(row) ?? text(row.score?.rank)) +
    ' ｜ 採用モデル ' + (unscoredLabel(row) && !modelLabel(row) ? unscoredLabel(row) : text(modelLabel(row))) + '</p>' +
    (row.internal ? '<p>' + (row.score?.state === "内部採点（未承認）" ? '内部採点（未承認）：' + number(row.score.score) +
      ' ｜ 採点日時 ' + time(row.score.scoredAt) : '未採点') + '</p><p>公開承認されていないため、的中判定と統計の対象外です。</p>'
    : row.pre ? '<p>発走前採点：' + number(row.score?.score) + ' ｜ 採点日時 ' + time(row.score?.scoredAt) + '</p>' : '') +
    (row.state === "unlinked" ? '<p>確定結果と発走前の正式採点を照合できません。</p>' : '') + resultBody +
    title("券種別の判定") + list(row.tickets, ticket =>
      text(ticket.kind) + "　" + carsText(ticket.cars) + "　<strong>" + outcomes[ticket.outcome] + "</strong>") +
    (row.pre ? '<button type="button" class="plain" data-race="' + escape(venue + "/" + race) +
      '">詳細分析</button>' : '') + '</div></details>';
}

export function historyView(state, day, rows, filters) {
  const inputs = dimensions.map(([name, label]) => {
    const values = new Map(rows.map(row => [dimension(row, name), name === "venue" ?
      row.pre?.venue_name || "場コード " + dimension(row, name) : dimension(row, name)]));
    return '<label>' + label + '<select name="' + name + '"><option value="">すべて</option>' +
      [...values].filter(([value]) => value).sort().map(([value, caption]) =>
        '<option value="' + escape(value) + '"' + (filters[name] === value ? " selected" : "") +
        ">" + text(caption) + "</option>").join("") + "</select></label>";
  }).join("");
  const messages = {disabled: "過去データの公開接続は準備中です。", loading: "過去データを取得中",
    empty: "この日の登録データはありません。", denied: "過去データの読み取り権限がありません。",
    network: "過去データの通信エラーです。", missing: "過去データに欠損があります。"};
  const matching = filterHistory(rows, filters);
  return '<section class="panel history-panel"><h1>個別レース検証</h1><form id="history-search" class="filters"><label>開催日' +
    '<input type="date" name="race_date" value="' + escape(day) + '" required></label>' + inputs +
    '<button type="submit" class="race-open">検索</button></form>' +
    (state === "ready" ? '<p role="status">' + matching.length + '件</p>' +
      (matching.map(renderHistoryRow).join("") || '<p class="empty">該当するレースはありません。</p>') :
      '<p class="empty" role="status">' + messages[state] + '</p>') + '</section>';
}
