import assert from "node:assert/strict";
import test from "node:test";

import {isPublicRace, mergeAdmin, PUBLIC_RANKS} from "./daily.mjs";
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

const schema3 = {schema_version: "3", publication_status: "approved_official_analysis_v1",
  model: {name: "a12_makuri", version: "3.0"}, tickets: [{kind: "ワイド", cars: [1, 2]}],
  riders: [{car_number: 1}, {car_number: 2}], breakdown: [{label: "x", points: 1}],
  bank_adjustment: 3, selection_reason: "理由", score_100: 61.9};
const statKeys = "term score score_rank escape makuri sashi mark first second third other win top2 top3 S H B".split(" ");
const detail = {venue_code: "28", race_number: 1, lines: [{cars: [1, 2]}], lines_status: "ok", riders_status: "ok",
  riders: [1, 2].map(n => ({car_number: n, name: "選手" + n, grade: "A1",
    stats: Object.fromEntries(statKeys.map(k => [k, 5]))}))};

test("2A: the administrator sees rider figures and lines of an approved race; a viewer does not", () => {
  const day = {state: "ready", races: [{...race(1, scored("A")), analysis: schema3, source_detail: detail}]};
  const admin = raceDetail(day, "28/1", true, true);
  assert.match(admin, /ライン構成/);
  assert.match(admin, /選手詳細成績/);
  assert.match(admin, /選手1/);
  assert.doesNotMatch(admin, /出走車番/);
  const viewer = raceDetail(day, "28/1", true, false);
  assert.doesNotMatch(viewer, /選手詳細成績|選手1/);
});

test("a source detail gap shows its stored reason, never a value", () => {
  const gap = {...detail, riders: null, riders_status: "missing_rider_feature", lines: null, lines_status: "not_published"};
  const html = raceDetail({state: "ready", races: [{...race(1, scored("A")), analysis: schema3, source_detail: gap}]},
    "28/1", true, true);
  assert.match(html, /選手情報の一部未掲載/);
  assert.match(html, /<h2>ライン構成<\/h2><p class="muted">未掲載<\/p>/);
});

test("rank-outside internal rows show the engine breakdown; unscored rows show the reason only", () => {
  const internal = {...race(5, {status: "internal_scored", score: 52, rank: "ランク外", scored_at: "2026-12-20T00:10:00Z"}),
    analysis: {model: {name: "a12_sashi", version: "3.0"}, score_100: 47.27, bank_adjustment: 0,
               breakdown: [{label: "バンク補正", points: 0}, {label: "先頭", points: 52}]}};
  const unscored = {...race(6, {status: "unscored", reason: "race_type_unknown", missing: []})};
  const day = {state: "ready", races: [internal, unscored]};
  const outside = raceDetail(day, "28/5", true, true);
  assert.match(outside, /内部採点（未承認）の内訳/);
  assert.match(outside, /配点内訳/);
  assert.match(outside, /47\.27<.*> \/ 100/);
  const none = raceDetail(day, "28/6", true, true);
  assert.match(none, /未採点の理由/);
  assert.match(none, /レース種別を判定できない/);
  assert.match(none, /記録なし/);
  assert.doesNotMatch(none, /配点内訳/);
  assert.doesNotMatch(raceDetail(day, "28/5", true, false), /配点内訳/);  // viewers never see internal rows
});

test("admin source detail requires proof of the same capture", () => {
  const ready = races => ({state: "ready", races});
  const official = race(1, scored("A"));
  const internal = {...official, capture_id: "first"};
  const detail = {venue_code: "28", race_number: 1, capture_id: "first"};
  assert.equal(mergeAdmin(ready([official]), ready([internal]), ready([detail])).races[0].source_detail, detail);
  assert.equal(mergeAdmin(ready([official]), ready([]), ready([detail])).races[0].source_detail, undefined);
  for (const conflict of [{capture_id: "different"}, {captured_at: "2026-12-20T00:05:00Z"}]) {
    assert.equal(mergeAdmin(ready([official]), ready([{...internal, ...conflict}]), ready([detail]))
      .races[0].source_detail, undefined);
  }
});

test("admin detail: line positions, 単騎, ジカ競り, scored line, maximum, version and plus/minus items", () => {
  const detail = {capture_id: "c5", riders: null, riders_status: "missing_rider_feature",
    lines: [{cars: [3, 1, 7]}, {cars: [5]}, {cars: [2, 4]}], lines_status: "ok", withdrawn: [],
    contest: null, contest_basis: "明示ではない記載「競り」のため未確認"};
  const internal = {...race(5, {status: "internal_scored", score: 52, rank: "ランク外", scored_at: "2026-12-20T00:10:00Z"}),
    capture_id: "c5", source_detail: detail,
    analysis: {model: {name: "a12_sashi", version: "3.0"}, maximum: 110, score_100: 47.27, bank_adjustment: -10,
               pair: [1, 3], breakdown: [{label: "バンク補正", points: -10}, {label: "先頭", points: 62}, {label: "番手", points: 0}]}};
  const html = raceDetail({state: "ready", races: [internal]}, "28/5", true, true);
  assert.match(html, /先頭 3番・番手 1番・後位 7番 <strong>（採点対象ライン）<\/strong>/);
  assert.match(html, /5<\/span><\/span> 単騎/);
  assert.doesNotMatch(html, /先頭 2番・番手 4番 <strong>/);
  assert.match(html, /<dt>ジカ競り<\/dt><dd>未確認<\/dd>/);
  assert.match(html, /<dt>判定根拠<\/dt><dd>明示ではない記載「競り」のため未確認<\/dd>/);
  assert.match(html, /<dt>最大点<\/dt><dd>110<\/dd>/);
  assert.match(html, /<dt>採点バージョン<\/dt><dd>3.0<\/dd>/);
  assert.match(html, /<dt>加点項目<\/dt><dd>先頭 \+62<\/dd>/);
  assert.match(html, /<dt>減点項目<\/dt><dd>バンク補正 -10<\/dd>/);
  assert.match(html, /内部採点のため未作成/);
  // Rows stored before the contest field show no contest line (nothing is guessed).
  const old = {...internal, source_detail: {...detail, contest: undefined, contest_basis: undefined}};
  delete old.source_detail.contest; delete old.source_detail.contest_basis;
  assert.doesNotMatch(raceDetail({state: "ready", races: [old]}, "28/5", true, true), /ジカ競り/);
  // Unscored: the excluded condition and the capture status.
  const excluded = {...race(6, {status: "excluded", reason: "direct_contest_confirmed", missing: []})};
  const none = raceDetail({state: "ready", races: [excluded]}, "28/6", true, true);
  assert.match(none, /<dt>状態<\/dt><dd>対象外<\/dd>/);
  assert.match(none, /ジカ競りあり（採点対象外）/);
  assert.match(none, /<dt>データ取得状況<\/dt><dd>取得済み（/);
});
