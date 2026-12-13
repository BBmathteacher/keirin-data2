import {modelName, raceState} from "./race-display.mjs";
import {escape, isPublicRace, labels, officialScore, sortedRaces, text, time} from "./daily.mjs";

const empty = message => '<p class="empty" role="status">' + message + '</p>';
const value = number => Number.isFinite(number) ? escape(number) : "欠損";
const field = (label, displayed) => '<div><dt>' + label + '</dt><dd>' + displayed + '</dd></div>';
const facts = fields => '<dl class="race-facts">' + fields.map(([label, displayed]) => field(label, displayed)).join("") + '</dl>';
const section = (title, body) => '<section class="race-section"><h2>' + title + '</h2>' + body + '</section>';
const list = (items, render) => Array.isArray(items) && items.length
  ? '<ul class="race-list">' + items.map(item => '<li>' + render(item) + '</li>').join("") + '</ul>'
  : '<p class="muted">欠損</p>';
const carValid = number => Number.isInteger(number) && number >= 1 && number <= 9;
const car = number => carValid(number)
  ? '<span class="car-number car-' + number + '" aria-label="' + number + '番車">' + number + '</span>' : "欠損";

export const raceKey = race => race.venue_code + "/" + race.race_number;

function approvedAnalysis(race, score, enabled) {
  const payload = race.analysis;
  return enabled && score.state === "正式採点済み" &&
    ["1", "2", "3"].includes(payload?.schema_version) && payload.publication_status === "approved_official_analysis_v1"
    ? payload : null;
}

function stamp(rank) {
  const valid = ["SS", "S", "A", "B"].includes(rank);
  const label = valid ? rank : rank === "ランク外" ? "ランク外" : "未採点";
  const kind = valid ? rank.toLowerCase() : rank === "ランク外" ? "outside" : "unscored";
  return '<span class="rank-mark rank-' + kind + '">' +
    (valid ? '<img class="race-stamp" src="assets/rank-' + kind + '.webp" alt="' + rank + ' 評価スタンプ">' : '') +
    '<strong>' + label + '</strong></span>';
}

function normalized(analysis) {
  const score = analysis.score_100;
  return Number.isFinite(score) && score >= 0 && score <= 100 ? '<strong class="normalized-score">' + value(score) + '</strong><span class="score-unit"> / 100</span>' : '欠損';
}

function model(analysis) {
  return text(analysis.model?.name) + " · " + text(analysis.model?.version);
}

function tickets(analysis) {
  return list(analysis.tickets, ticket => '<strong>' + text(ticket?.kind) + '</strong> ' +
    (Array.isArray(ticket?.cars) && ticket.cars.length && ticket.cars.every(carValid)
      ? '<span class="car-group">' + ticket.cars.map(car).join("") + '</span>' : "欠損"));
}

function compactTickets(analysis) {
  const selected = Array.isArray(analysis.tickets) ? analysis.tickets : [];
  const pairKey = ticket => Array.isArray(ticket?.cars) && ticket.cars.length === 2 &&
    ticket.cars.every(carValid) && ticket.cars[0] !== ticket.cars[1]
    ? [...ticket.cars].sort((a,b) => a-b).join("/") : null;
  const items = selected.flatMap(ticket => {
    const key = pairKey(ticket);
    if (!key || !["ワイド","2車複"].includes(ticket.kind)) return [ticket];
    const paired = selected.some(other => other.kind === (ticket.kind === "ワイド" ? "2車複" : "ワイド") &&
      pairKey(other) === key);
    return !paired ? [ticket] : ticket.kind === "ワイド" ? [{...ticket, kind:"ワイド・二車複"}] : [];
  });
  return tickets({tickets:items});
}

function overview(race, score, analysis) {
  return facts([
    ["発走予定", time(race.scheduled_start_at)],
    ["級班", text(race.grade)],
    ["元スコア", score.rank ? '<span class="original-score">' + value(score.score) + '</span>' : score.state],
    ...(analysis ? [["100点換算", normalized(analysis)], ["採用モデル", model(analysis)]] : []),
    ["データ取得日時", time(race.captured_at)],
    ["採点日時", score.rank ? time(score.scoredAt) : score.state],
  ]);
}

function publicationMeta(data) {
  const updated = data.updatedAt === undefined ? "未登録" : time(data.updatedAt);
  return '<p class="muted publication-meta" role="status">データ状態：公開済み ／ 最終更新日時：' + updated + '</p>';
}

export function raceCards(data, period, enabled, showAll = false, rankFilter = "all", order = "start", optionsOpen = false) {
  if (data.state !== "ready") return empty(labels[data.state]);
  // Viewers see SS/S/A/B only; administrators also see rank-outside and unscored races.
  const visible = sortedRaces(data.races, period).filter(race => showAll || isPublicRace(race));
  const options = [["all","全件"],["SS","SS"],["S","S"],["A","A"],["B","B"],
    ...(showAll ? [["outside","ランク外"],["unscored","未採点・欠損"]] : [])];
  const category = race => {
    const rank = officialScore(race).rank;
    return rank === "ランク外" ? "outside" : rank || "unscored";
  };
  const selected = options.some(([key]) => key === rankFilter) ? rankFilter : "all";
  const races = visible.filter(race => selected === "all" || category(race) === selected);
  const converted = race => {
    const analysis = approvedAnalysis(race, officialScore(race), enabled) ?? (showAll ? race.analysis : null);
    const score = analysis?.score_100;
    return Number.isFinite(score) && score >= 0 && score <= 100 ? score : -Infinity;
  };
  if (order === "score") races.sort((a, b) => converted(b) - converted(a));
  if (order === "venue") races.sort((a, b) =>
    (a.venue_name ?? "").localeCompare(b.venue_name ?? "", "ja") ||
    a.venue_code.localeCompare(b.venue_code) || a.race_number - b.race_number);
  const sorting = '<label class="race-order">並び替え<select data-race-order>' +
    [["start","発走順"],["score","100点換算スコア順"],["venue","開催場順"]].map(([key,label]) =>
      '<option value="' + key + '"' + (order === key ? ' selected' : '') + '>' + label + '</option>').join("") +
    '</select></label>';
  const controls = '<div class="rank-filters" role="group" aria-label="ランク別表示">' +
    options.map(([key,label]) => '<button type="button" class="rank-filter rank-' + key.toLowerCase() +
      '" data-rank-filter="' + key + '" aria-pressed="' + (selected === key) + '">' +
      '<strong>' + label + '</strong><small>' + visible.filter(race => key === "all" || category(race) === key).length +
      '件</small></button>').join("") + '</div><p class="muted" role="status">' + races.length + '件表示</p>';
  const settings = '<details class="compact-filter" data-race-settings' + (optionsOpen ? ' open' : '') +
    '><summary>更新情報・並び替え</summary>' + publicationMeta(data) + sorting + '</details>';
  if (!races.length) return settings + controls + empty(!visible.length ? "該当する時間帯の登録データなし" : "該当するランクの登録データなし");
  return settings + controls + '<div class="race-cards">' + races.map(race => {
    const score = officialScore(race);
    const analysis = approvedAnalysis(race, score, enabled);
    const shown = analysis ?? (showAll && race.scoring?.status === "internal_scored" ? race.analysis : null);
    const [state, caption] = raceState(race.scheduled_start_at, data.resultStates?.get(raceKey(race)));
    const scheduled = time(race.scheduled_start_at).match(/\d{2}:\d{2}/)?.[0] ?? "時刻未取得";
    return '<article class="race-card"><header class="race-heading"><div><p class="race-venue">' +
      text(race.venue_name) + ' · ' + text(race.grade) + '</p><h3>' + race.race_number + 'R</h3></div><div class="race-rank">' +
      stamp(score.rank) + '</div></header><p class="race-state state-' + state + '">' + scheduled + ' · ' + caption +
      '</p>' + (shown ? facts([["100点換算", normalized(shown)], ["採用モデル", text(modelName(shown.model?.name))]]) : '') +
      (analysis ? '<div class="race-tickets"><strong>券種・買い目</strong>' + compactTickets(analysis) + '</div>' : '') +
      '<button type="button" class="race-open" data-race="' + raceKey(race) + '">詳細分析 <span aria-hidden="true">›</span></button></article>';
  }).join("") + '</div>';
}

const riderFields = [
  ["term", "期別"], ["score", "競走得点"], ["score_rank", "得点順位"],
  ["escape", "逃"], ["makuri", "捲"], ["sashi", "差"], ["mark", "マーク"],
  ["first", "1着"], ["second", "2着"], ["third", "3着"], ["other", "着外"],
  ["win", "勝率 (%)"], ["top2", "2連対率 (%)"], ["top3", "3連対率 (%)"],
  ["S", "S"], ["H", "H"], ["B", "B"],
];

// Schema 2: a stat the source did not provide is null with a recorded reason; a measured 0 shows as 0.
const reasons = {not_published: "未掲載", failed: "読取不可", not_applicable: "対象外"};
const stat = (rider, key) => rider?.stats?.[key] === null && reasons[rider?.missing?.[key]]
  ? '<span class="muted">' + reasons[rider.missing[key]] + '</span>' : value(rider?.stats?.[key]);

function riders(analysis) {
  // Schema 3 (invitation-only): car numbers only; source detail is administrator only.
  if (analysis.schema_version === "3") return Array.isArray(analysis.riders) && analysis.riders.length
    ? '<span class="car-group">' + analysis.riders.map(rider => car(rider?.car_number)).join("") + '</span>'
    : '<p class="muted">欠損</p>';
  return list(analysis.riders, rider =>
    '<div class="rider-heading">' + car(rider?.car_number) + ' <strong>' + text(rider?.name) +
    '</strong> <span>' + text(rider?.grade) + '</span></div>' +
    facts(riderFields.map(([key, label]) => [label, stat(rider, key)])));
}

const lines = items => list(items, line => {
  const cars = Array.isArray(line) ? line : line?.cars;
  return Array.isArray(cars) && cars.length && cars.every(carValid)
    ? '<span class="car-group">' + cars.map(car).join("") + '</span>' : "欠損";
});

// Administrator source detail: the order inside a forecast line gives 先頭・番手・後位; a line of one is 単騎.
// The scored line is the one holding the adopted pair's first car (internal or approved analysis).
const positionLabel = index => index === 0 ? "先頭" : index === 1 ? "番手" : "後位";
const contestText = {true: "あり（明示記載）", false: "なし", null: "未確認"};
function forecastLines(items, pair) {
  const lead = Array.isArray(pair) ? pair[0] : null;
  return list(items, line => {
    const cars = Array.isArray(line) ? line : line?.cars;
    if (!Array.isArray(cars) || !cars.length || !cars.every(carValid)) return "欠損";
    return '<span class="car-group">' + cars.map(car).join("") + '</span> ' +
      (cars.length === 1 ? "単騎" : cars.map((c, i) => positionLabel(i) + " " + escape(c) + "番").join("・")) +
      (lead !== null && cars.includes(lead) ? ' <strong>（採点対象ライン）</strong>' : "");
  });
}

// Administrator only (decision 2A): rider figures and line forecasts from the source detail document.
// A missing part is shown with its stored reason; nothing is filled in.
const detailReasons = {missing_rider_feature: "選手情報の一部未掲載", not_published: "未掲載"};
function sourceSections(detail, pair) {
  if (!detail) return "";
  const contest = Object.hasOwn(detail, "contest") ? facts([["ジカ競り", contestText[String(detail.contest)] ?? "未確認"],
    ["判定根拠", text(detail.contest_basis)]]) : "";
  return section("ライン構成", (detail.lines ? forecastLines(detail.lines, pair)
      : '<p class="muted">' + (detailReasons[detail.lines_status] ?? "欠損") + '</p>') + contest) +
    section("選手詳細成績", detail.riders ? riders({schema_version: "2", riders: detail.riders})
      : '<p class="muted">' + (detailReasons[detail.riders_status] ?? "欠損") + '</p>');
}

const breakdownSections = analysis =>
  section("配点内訳", list(analysis.breakdown, entry => facts([
    ["項目", text(entry?.label)], ["配点", Number.isFinite(entry?.points) ? '<strong class="points-' + (entry.points < 0 ? "minus" : "plus") + '">' + (entry.points > 0 ? "+" : "") + value(entry.points) + "</strong>" : "欠損"],
  ]))) +
  section("バンク補正・採用理由", facts([
    ["バンク補正", value(analysis.bank_adjustment)],
    // Internal (unapproved) rows have no written reason: the plus and minus items come from the stored breakdown.
    ["採用理由", analysis.selection_reason === undefined && Array.isArray(analysis.breakdown)
      ? '<span class="muted">内部採点のため未作成</span>' : text(analysis.selection_reason)],
    ...(analysis.selection_reason === undefined && Array.isArray(analysis.breakdown) ? [
      ["加点項目", signed(analysis.breakdown, 1)], ["減点項目", signed(analysis.breakdown, -1)]] : []),
  ]));
const signed = (entries, sign) => {
  const picked = entries.filter(e => Number.isFinite(e?.points) && Math.sign(e.points) === sign);
  return picked.length ? picked.map(e => text(e.label) + (e.points > 0 ? " +" : " ") + value(e.points)).join("、") : "なし";
};

// Unscored races: the engine's reason and the items it recorded as missing (never a made-up breakdown).
const unscoredReasons = {
  race_type_unknown: "レース種別を判定できない", line_unknown: "ライン構成を判定できない",
  grade_unknown: "級班を判定できない", class_unknown: "級班を判定できない", term_unknown: "期別を判定できない",
  required_input_missing: "採点に必要な項目が欠損", direct_contest_unknown: "競りの有無を判定できない",
  grade_or_meeting_unknown: "級班または開催区分を判定できない", outside_challenge: "チャレンジの対象外",
  no_eligible_candidate: "条件を満たす候補なし", no_eligible_model: "条件を満たすモデルなし",
  no_eligible_lead: "条件を満たす先頭なし", no_eligible_term: "対象期の選手なし",
  model_comparison_incomplete: "モデル比較が未完了", candidate_comparison_incomplete: "候補比較が未完了",
  top_models_have_different_pairs: "最高点モデルの組が異なる", same_pair_tie: "同点の組", direct_contest_confirmed: "ジカ競りあり（採点対象外）",
};
function unscoredSection(score, captured) {
  const reason = score?.reason;
  const missing = Array.isArray(score?.missing) ? score.missing : [];
  return section("未採点の理由", facts([
    ["状態", text(score?.status === "excluded" ? "対象外" : score?.status === "missing_data" ? "欠損" : "未採点")],
    ["理由", typeof reason === "string" && reason ? escape(unscoredReasons[reason] ?? reason) : "欠損"],
    ["欠損項目", missing.length ? missing.map(escape).join("、") : '<span class="muted">記録なし</span>'],
    ["データ取得状況", captured ? "取得済み（" + time(captured) + "）" : '<span class="muted">取得記録なし</span>'],
  ]));
}

export function raceDetail(data, key, enabled, showAll = false) {
  if (data.state !== "ready") return empty(labels[data.state]);
  const race = data.races.find(item => raceKey(item) === key && (showAll || isPublicRace(item)));
  if (!race) return empty("対象レースの登録データなし");
  const score = officialScore(race);
  const analysis = approvedAnalysis(race, score, enabled);
  const detail = showAll ? race.source_detail : null;
  const internal = showAll && !analysis && race.scoring?.status === "internal_scored" &&
    Array.isArray(race.analysis?.breakdown) ? race.analysis : null;
  let body;
  if (analysis) {
    body = section("券種・買い目", tickets(analysis)) +
      (analysis.schema_version === "3" ? (detail ? sourceSections(detail, race.scored_pair) : section("出走車番", riders(analysis))) :
        section("ライン構成", lines(analysis.lines)) + section("選手詳細成績", riders(analysis))) +
      breakdownSections(analysis);
  } else if (internal) {
    body = '<p class="muted">内部採点（未承認）の内訳です。買い目は公開対象レースのみ作成されます。</p>' +
      facts([["100点換算", normalized(internal)], ["採用モデル", model(internal)],
        ["最大点", Number.isFinite(internal.maximum) ? value(internal.maximum) : "欠損"],
        ["採点バージョン", text(internal.model?.version)]]) +
      sourceSections(detail, internal.pair ?? race.scored_pair) + breakdownSections(internal);
  } else if (showAll && ["unscored", "excluded", "missing_data"].includes(race.scoring?.status)) {
    body = unscoredSection(race.scoring, race.captured_at) + sourceSections(detail);
  } else {
    body = '<p class="empty">公開用の詳細分析データ未登録</p>' + sourceSections(detail);
  }
  return '<article class="race-detail"><header class="race-heading"><h1 tabindex="-1">' +
    text(race.venue_name) + ' ' + race.race_number + 'R 詳細分析</h1><div class="race-rank">' +
    stamp(score.rank) + '</div></header>' + publicationMeta(data) + overview(race, score, analysis) + body + '</article>';
}
