import assert from "node:assert/strict";
import test from "node:test";

import {isPublicRace, PUBLIC_RANKS} from "./daily.mjs";
import {raceCards, raceDetail} from "./race-cards.mjs";

const start = "2026-12-20T03:00:00Z";
const race = (number, scoring) => ({venue_code: "28", venue_name: "検証場", race_number: number, grade: "A3",
  period: "day", scheduled_start_at: start, captured_at: "2026-12-20T00:00:00Z", scoring});
const scored = rank => ({status: "official_scored", final_score_allowed: true, score: 10, rank,
  scored_at: "2026-12-20T00:10:00Z"});
const races = [race(1, scored("SS")), race(2, scored("S")), race(3, scored("A")), race(4, scored("B")),
  race(5, scored("ランク外")), race(6, {status: "unscored"}), race(7, {status: "missing_data"}),
  race(8, {status: "internal_scored", score: 100, rank: "SS", scored_at: "2026-12-20T00:10:00Z"})];
const data = {state: "ready", races};
const shown = html => [...html.matchAll(/<h3>(\d+)R<\/h3>/g)].map(match => Number(match[1]));

test("public ranks are SS, S, A and B", () => {
  assert.deepEqual(PUBLIC_RANKS, ["SS", "S", "A", "B"]);
  assert.deepEqual(races.filter(isPublicRace).map(r => r.race_number), [1, 2, 3, 4]);
});

test("viewer cards hide rank-outside, unscored and missing races", () => {
  assert.deepEqual(shown(raceCards(data, "", false)), [1, 2, 3, 4]);
  assert.match(raceDetail(data, "28/5", false), /対象レースの登録データなし/);
});

test("administrator cards show every race", () => {
  assert.match(raceDetail(data, "28/5", false, true), /race-detail/);
  assert.match(raceCards({state: "ready", races: [races[7]]}, "", false, true), /内部採点（未承認）|SS/);
  assert.deepEqual(shown(raceCards(data, "", false, true)), [1, 2, 3, 4, 5, 6, 7, 8]);
});

test("a viewer day with only hidden races reads as no registered race", () => {
  assert.match(raceCards({state: "ready", races: races.slice(4)}, "", false), /該当する時間帯の登録データなし/);
});

test("schema 2 shows a reasoned gap as 未掲載 and a measured 0 as 0", () => {
  const stats = Object.fromEntries("term score score_rank escape makuri sashi mark first second third other win top2 top3 S H B"
    .split(" ").map(key => [key, 1]));
  const rider = number => ({car_number: number, name: "選手" + number, grade: "A1",
    stats: {...stats, H: null, B: 0}, missing: {H: "not_published"}});
  const analysis = {schema_version: "2", publication_status: "approved_official_analysis_v1",
    model: {name: "a12_escape", version: "1.0"}, tickets: [{kind: "ワイド", cars: [1, 2]}],
    lines: [{cars: [1, 2]}], riders: [rider(1), rider(2)], breakdown: [{label: "x", points: 1}],
    bank_adjustment: 0, selection_reason: "理由"};
  const html = raceDetail({state: "ready", races: [{...race(1, scored("A")), analysis}]}, "28/1", true);
  assert.match(html, /<dt>H<\/dt><dd><span class="muted">未掲載<\/span><\/dd>/);
  assert.match(html, /<dt>B<\/dt><dd>0<\/dd>/);
  assert.doesNotMatch(html, /<dt>H<\/dt><dd>0<\/dd>/);
});

test("schema 3 (invitation-only) shows own analysis and car numbers, no source detail", () => {
  const analysis = {schema_version: "3", publication_status: "approved_official_analysis_v1",
    model: {name: "a12_escape", version: "1.0"}, tickets: [{kind: "ワイド", cars: [1, 2]}],
    riders: [{car_number: 1}, {car_number: 2}], breakdown: [{label: "x", points: 1}],
    bank_adjustment: 0, selection_reason: "理由"};
  const html = raceDetail({state: "ready", races: [{...race(1, scored("A")), analysis}]}, "28/1", true);
  assert.match(html, /出走車番/);
  assert.match(html, /理由/);
  assert.doesNotMatch(html, /選手詳細成績|ライン構成/);
});
