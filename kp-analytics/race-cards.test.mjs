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
