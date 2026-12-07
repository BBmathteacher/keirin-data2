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
  if (!rank || rank === "ランク外") return '<span class="muted">' + (rank || "—") + '</span>';
  return '<img class="race-stamp" src="assets/rank-' + rank.toLowerCase() + '.png" alt="' +
    rank + ' 評価スタンプ"><span>' + rank + '</span>';
}

function normalized(analysis) {
  const score = analysis.score_100;
  return Number.isFinite(score) && score >= 0 && score <= 100 ? value(score) + ' / 100' : '欠損';
}

function model(analysis) {
  return text(analysis.model?.name) + " · " + text(analysis.model?.version);
}

function tickets(analysis) {
  return list(analysis.tickets, ticket => '<strong>' + text(ticket?.kind) + '</strong> ' +
    (Array.isArray(ticket?.cars) && ticket.cars.length && ticket.cars.every(carValid)
      ? '<span class="car-group">' + ticket.cars.map(car).join("") + '</span>' : "欠損"));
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

export function raceCards(data, period, enabled, showAll = false) {
  if (data.state !== "ready") return empty(labels[data.state]);
  // Viewers see SS/S/A/B only; administrators also see rank-outside and unscored races.
  const races = sortedRaces(data.races, period).filter(race => showAll || isPublicRace(race));
  if (!races.length) return empty("該当する時間帯の登録データなし");
  return publicationMeta(data) + '<div class="race-cards">' + races.map(race => {
    const score = officialScore(race);
    const analysis = approvedAnalysis(race, score, enabled);
    return '<article class="race-card"><header class="race-heading"><div><p class="race-venue">' +
      text(race.venue_name) + '</p><h3>' + race.race_number + 'R</h3></div><div class="race-rank">' +
      stamp(score.rank) + '</div></header>' + overview(race, score, analysis) +
      (analysis ? '<div class="race-tickets"><strong>券種・買い目</strong>' + tickets(analysis) + '</div>' : '') +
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

export function raceDetail(data, key, enabled, showAll = false) {
  if (data.state !== "ready") return empty(labels[data.state]);
  const race = data.races.find(item => raceKey(item) === key && (showAll || isPublicRace(item)));
  if (!race) return empty("対象レースの登録データなし");
  const score = officialScore(race);
  const analysis = approvedAnalysis(race, score, enabled);
  return '<article class="race-detail"><header class="race-heading"><h1 tabindex="-1">' +
    text(race.venue_name) + ' ' + race.race_number + 'R 詳細分析</h1><div class="race-rank">' +
    stamp(score.rank) + '</div></header>' + publicationMeta(data) + overview(race, score, analysis) +
    (analysis ?
      section("券種・買い目", tickets(analysis)) +
      (analysis.schema_version === "3" ? section("出走車番", riders(analysis)) :
      section("ライン構成", list(analysis.lines, line => {
        const cars = Array.isArray(line) ? line : line?.cars;
        return Array.isArray(cars) && cars.length && cars.every(carValid)
          ? '<span class="car-group">' + cars.map(car).join("") + '</span>' : "欠損";
      })) +
      section("選手詳細成績", riders(analysis))) +
      section("配点内訳", list(analysis.breakdown, entry => facts([
        ["項目", text(entry?.label)], ["配点", value(entry?.points)],
      ]))) +
      section("バンク補正・採用理由", facts([
        ["バンク補正", value(analysis.bank_adjustment)], ["採用理由", text(analysis.selection_reason)],
      ]))
      : '<p class="empty">公開用の詳細分析データ未登録</p>') + '</article>';
}
