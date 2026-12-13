import assert from "node:assert/strict";
import test from "node:test";

import {researchCoverage, researchMonths, researchSummary, researchView, validResearch} from "./research-stats.mjs";

const doc = {
  schema_version: "kr_research_backdata_v1", month: "2026-12", label: "研究用・遡及採点（発走後取得）",
  stakes: {SS: 2000, S: 2000, A: 1000, B: 500},
  rows: [
    ["2026-12-05", "timeline", "A", "challenge", "ワイド", 1, 1, 1, 200],
    ["2026-12-05", "timeline", "A", "challenge", "2車複", 1, 1, 0, 0],
    ["2026-12-05", "100", "SS", "challenge", "ワイド", 2, 2, 1, 300],
    ["2026-12-05", "100", "SS", "challenge", "2車複", 2, 2, 1, 900],
    ["2026-12-05", "100", "ランク外", "s_makuri", "ワイド", 1, 1, 0, 0],
    ["2026-12-05", "100", "ランク外", "s_makuri", "2車複", 1, 1, 0, 0],
    ["2026-12-20", "100", "B", "a12_sashi", "ワイド", 1, 1, 1, 120],
    ["2026-12-20", "100", "B", "a12_sashi", "2車複", 1, 1, 0, 0],
    ["2026-12-05", "0", "B", "challenge", "ワイド", 2, 2, 2, 300],
    ["2026-12-05", "0", "B", "challenge", "2車複", 2, 2, 0, 0],
  ],
  coverage: [["2026-12-05", 10, 70, 9, 1, 10, 6, 2, 1, 1], ["2026-12-20", 5, 35, 5, 0, 4, 3, 1, 1, 0]],
  notes: {bank: "注記"},
};
const week = {start: "2026-11-30", end: "2026-12-06"};

test("totals per condition and purchase; rank-outside kept apart from SS-B", () => {
  const flat = researchSummary([doc], week, "100", "flat");
  const ss = flat.ranks[0];
  assert.equal(ss.races, 2);
  assert.equal(ss.settled, 4);
  assert.equal(ss.hits, 2);
  assert.equal(ss.returnRate, 300);  // (300 + 900) / 400
  assert.equal(ss.tickets[0].returnRate, 150);
  assert.equal(flat.ranked.races, 2);
  assert.equal(flat.ranks[4].races, 1);
  assert.equal(flat.models.s_makuri.races, 0);  // SS-B only, as in the official view
  const policy = researchSummary([doc], week, "100", "policy");
  assert.equal(policy.ranks[0].wager, 8000);
  assert.equal(policy.ranks[0].returned, 24000);
  assert.equal(policy.ranks[4].returnRate, null);  // no stake for rank-outside
  assert.equal(policy.ranks[4].hitRate, 0);
  const none = researchSummary([doc], week, "0", "flat");
  assert.equal(none.ranks[3].races, 2);
  assert.equal(none.ranks[0].races, 0);
});

test("coverage rates and months of a period", () => {
  const c = researchCoverage([doc], {start: "2026-12-01", end: "2026-12-31"});
  assert.equal(c.days, 2);
  assert.equal(c.races, 15);
  assert.equal(c.missingRate, 100 / 15);
  assert.equal(c.scorableRate, 60);
  assert.equal(c.scorableModelRate, 9 / 14 * 100);
  assert.deepEqual(researchMonths("2026-12-01", "week"), ["2026-11", "2026-12"]);
  assert.deepEqual(researchMonths("2026-11-15", "month"), ["2026-11"]);
});

test("only a research document of the requested month is accepted", () => {
  assert.ok(validResearch(doc, "2026-12"));
  assert.ok(!validResearch(doc, "2026-11"));
  assert.ok(!validResearch({...doc, label: "正式"}, "2026-12"));
  assert.ok(!validResearch({...doc, rows: [["2026-12-05", "100", "B", "x", "2車単", 1, 1, 1, 0]]}, "2026-12"));
  assert.ok(!validResearch({...doc, rows: [["2026-12-05", "100", "B", "x", "ワイド", 1, 1, 2, 0]]}, "2026-12"));
});

test("the view always states after-start capture and separation; no exacta", () => {
  const html = researchView("ready", "2026-12-05", "week", [doc], {condition: "timeline", purchase: "flat"}, "2026-12-13", "<header></header>");
  assert.match(html, /発走後に取得/);
  assert.match(html, /正式運用成績とは合算していません/);
  assert.match(html, /バンク補正の比較/);
  for (const c of ["補正100%", "補正75%", "補正50%", "補正25%", "補正0%", "時系列制約あり"]) assert.ok(html.includes(c));
  assert.match(html, /未来情報を含む参考/);
  assert.doesNotMatch(html, /全レースへ適用した参考値です/);  // default: time-consistent, no warning
  const retro = researchView("ready", "2026-12-05", "week", [doc], {condition: "100"}, "2026-12-13", "");
  assert.match(retro, /全レースへ適用した参考値です。未来情報を含み/);
  const timeline = researchSummary([doc], week, "timeline", "flat");
  assert.equal(timeline.ranks[2].races, 1);
  assert.equal(timeline.ranks[0].races, 0);
  assert.doesNotMatch(html, /二車単|2車単/);
  const empty = researchView("ready", "2026-10-05", "week", [], {}, "2026-12-13", "");
  assert.match(empty, /この期間の研究データなし/);
  assert.match(empty, /発走後に取得/);
  assert.match(researchView("denied", "2026-12-05", "week", [], {}, "2026-12-13", ""), /読み取り権限がありません/);
});
