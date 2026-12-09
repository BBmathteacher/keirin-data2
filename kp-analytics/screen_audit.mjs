// Screen audit: renders one stored day through the site's own modules (the same functions index.html
// calls) and prints counts only: how many races each view shows, which sections appear, and how many
// fields show "欠損". No race, rider or payout content is printed.
//   node kp-analytics/screen_audit.mjs screen-day.json
import {readFileSync} from "node:fs";
import {raceCards, raceDetail, raceKey} from "./race-cards.mjs";
import {joinHistory, historyView} from "./history.mjs";
import {mergeAdmin} from "./daily.mjs";
import {collectStatistics, dateRange, periodKey} from "./statistics.mjs";
import {statisticsView} from "./statistics-view.mjs";

const {day, public: pub, internal, source_detail: detail, results} = JSON.parse(readFileSync(process.argv[2], "utf8"));
const config = JSON.parse(readFileSync(new URL("./auth-config.json", import.meta.url), "utf8"));
const analysisEnabled = config.publicAnalysisContract === "official_analysis_v1";
const policy = config.approvedVirtualPurchase ?? null;
const ready = doc => doc?.races?.length ? {state: "ready", races: doc.races, updatedAt: doc.updated_at} : {state: "empty"};
const count = (html, word) => html.split(word).length - 1;
// Labels of the fields shown as "欠損" (field label is the <dt> just before the <dd>).
function missingLabels(html) {
  const found = {};
  for (const match of html.matchAll(/<dt>([^<]+)<\/dt><dd>(?:<[^>]+>)*欠損/g)) found[match[1]] = (found[match[1]] ?? 0) + 1;
  for (const match of html.matchAll(/<h2>([^<]+)<\/h2><p class="muted">欠損<\/p>/g)) found[match[1]] = (found[match[1]] ?? 0) + 1;
  const venues = count(html, '<p class="race-venue">欠損') + count(html, '<h1 tabindex="-1">欠損 ');
  if (venues) found["開催場名"] = venues;
  return found;
}

// Administrator view: the same merge as refreshDaily in index.html (approved races keep their analysis,
// every other race comes from the internal document, source detail attached).
const publicDaily = ready(pub);
const admin = mergeAdmin(publicDaily, ready(internal), ready(detail));
const report = {day};
for (const [name, data, showAll] of [["viewer", publicDaily, false], ["admin", admin, true]]) {
  const cards = raceCards(data, "", analysisEnabled, showAll);
  const view = {cards: count(cards, '<article class="race-card">'), missing: missingLabels(cards),
                periods: Object.fromEntries(["day", "night", "midnight"].map(p =>
                  [p, count(raceCards(data, p, analysisEnabled, showAll), '<article class="race-card">')]))};
  const sections = {}, detailMissing = {};
  for (const race of data.races ?? []) {
    const html = raceDetail(data, raceKey(race), analysisEnabled, showAll);
    if (html.includes("対象レースの登録データなし")) continue;
    for (const match of html.matchAll(/<h2>([^<]+)<\/h2>/g)) sections[match[1]] = (sections[match[1]] ?? 0) + 1;
    if (html.includes("公開用の詳細分析データ未登録")) sections["(詳細分析なし)"] = (sections["(詳細分析なし)"] ?? 0) + 1;
    for (const [label, n] of Object.entries(missingLabels(html))) detailMissing[label] = (detailMissing[label] ?? 0) + n;
  }
  report[name] = {...view, detail_sections: sections, detail_missing: detailMissing};
}

// Past data (結果・収支): approved races joined with the results document; administrators also see the
// internal rows of races that were not approved.
for (const [name, internalRaces] of [["history", []], ["history_admin", internal?.races ?? []]]) {
  const rows = joinHistory(day, publicDaily.races ?? [], results?.races ?? [], analysisEnabled, internalRaces);
  const history = historyView(rows.length ? "ready" : "empty", day, rows, {});
  report[name] = {rows: rows.length, states: {}, outcomes: {},
                  missing_technique: count(history, "決まり手 欠損"),
                  missing_other: count(history, "欠損") - count(history, "決まり手 欠損"),
                  venue_code_only: count(history, "場コード "), without_analysis: rows.filter(r => !r.pre).length};
  for (const row of rows) {
    report[name].states[row.state] = (report[name].states[row.state] ?? 0) + 1;
    for (const t of row.tickets) report[name].outcomes[t.kind + ":" + t.outcome] = (report[name].outcomes[t.kind + ":" + t.outcome] ?? 0) + 1;
  }
}

// Weekly and monthly statistics (統計データ), as refreshStatistics builds them.
const facts = collectStatistics(day, publicDaily.races ?? [], results?.races ?? [], analysisEnabled);
report.statistics = {facts: facts.length};
for (const period of ["week", "month"]) {
  const days = dateRange(periodKey(day, period) + (period === "month" ? "-01" : ""), day);
  const html = statisticsView("ready", {from: days[0], to: day, period, model: "", version: ""}, facts, days,
                              pub?.updated_at ?? null, policy, 0);
  const overall = html.match(/<th scope="row">全体<\/th><td>([^<]+)<\/td><td>([^<]+)<\/td><td>(\d+)<\/td><td>(\d+)<\/td>/);
  report.statistics[period] = {days: days.length, return_rate_shown: overall ? overall[1] !== "–" : false,
    hit_rate_shown: overall ? overall[2] !== "–" : false, eligible: overall ? Number(overall[3]) : null,
    hits: overall ? Number(overall[4]) : null, rank_rows: count(html, "ランク別") ? 4 : 0,
    exacta_eligible: Number((html.match(/<th scope="row">2車単<\/th><td>[^<]+<\/td><td>[^<]+<\/td><td>(\d+)/) ?? [])[1] ?? 0),
    policy_message: html.includes("承認済みの仮想購入条件")};
}
console.log(JSON.stringify(report));
