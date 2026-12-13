import assert from "node:assert/strict";
import test from "node:test";

import {backDays, backDataView, backPeriod} from "./back-data.mjs";
import {backDataSummary} from "./statistics.mjs";

const day = "2026-12-11";
const standard = {race_date: day, race_key: "28/1", rank: "A", score: 90, model_id: "a12_escape",
  model_version: "3.0", result_state: "final", ticket_type: "ワイド", outcome: "hit", payout: 250};
const policy = {status:"approved", id:"fixture", version:"1", effective_from:"2026-12-01", unit_yen:100,
  stakes:{"ワイド":200,"2車複":100}};

test("week is Monday through Sunday and calendar month includes leap day", () => {
  assert.deepEqual(backPeriod("2027-01-01","week"), {start:"2026-12-28", end:"2027-01-03"});
  assert.deepEqual(backPeriod("2028-03-31","month",-1), {start:"2028-02-01", end:"2028-02-29"});
  assert.deepEqual(backDays(day,"week",day).slice(-2), ["2026-12-10", day]);
  assert.equal(backDays(day,"month",day)[0], "2026-11-01");
});

test("race totals and eligible ticket totals differ, with version isolation and no exacta", () => {
  const facts = [standard, {...standard, ticket_type:"2車複", outcome:"miss", payout:0},
    {...standard, outcome:"refund", payout:100}, {...standard, outcome:"hit", duplicate_ticket:true},
    {...standard, ticket_type:"2車単", payout:999}, {...standard, model_version:"2.2", payout:999},
    {...standard, race_key:"28/2", result_state:"unlinked", ticket_type:null}];
  const {ranks, models} = backDataSummary(facts, policy, "3.0");
  const a = ranks[2];
  assert.equal(a.races, 2);
  assert.equal(a.eligible, 2);
  assert.equal(a.hits, 1);
  assert.equal(a.hitRate, 50);
  assert.equal(a.wager, 300n);
  assert.equal(a.returned, 500n);
  assert.ok(Math.abs(a.returnRate - 500 / 3) < 1e-10);
  assert.equal(a.tickets[0].returnRate, 250);
  assert.equal(a.tickets[1].returnRate, 0);
  assert.equal(models.a12_escape.races, 2);
  assert.equal(backDataSummary(facts, null, "3.0").ranks[2].wager, null);
  assert.equal(backDataSummary([], policy, "3.0").ranks[2].hitRate, null);
});

test("period comparison and empty states show explicit denominators and missing rates", () => {
  const previous = {...standard, race_date:"2026-12-04", outcome:"miss", payout:0};
  const html = backDataView("ready", day, "week", [standard,previous], "3.0", policy, null, day);
  assert.match(html, /前週比　的中率 \+100.0 pt/);
  assert.match(html, /判定済み券数/);
  assert.match(html, /A級1・2班 逃げ/);
  assert.doesNotMatch(html, /二車単|2車単/);
  const empty = backDataView("ready", day, "month", [], "", policy, null, day);
  assert.match(empty, /この期間の対象データなし/);
  assert.doesNotMatch(empty, /0\.0%/);
});

test("trend sums payout and stake across the bucket and preserves missing days", async () => {
  const {backTrend} = await import("./statistics.mjs");
  const facts = [{...standard, bank_adjustment:-10},
    {...standard, race_key:"28/2", race_date:"2026-12-12", ticket_type:"2車複", outcome:"miss", payout:0, bank_adjustment:0}];
  const days = ["2026-12-10","2026-12-11","2026-12-12"];
  const weekly = backTrend(facts, days, policy, "3.0", {period:"week"});
  assert.equal(weekly[0].count,2);
  assert.equal(weekly[0].hit,50);
  assert.ok(Math.abs(weekly[0].returned - 500/3) < 1e-10);
  assert.equal(weekly[0].balance,200);
  const daily = backTrend(facts, days, policy, "3.0", {period:"day",bank:"negative"});
  assert.deepEqual(daily.map(row=>row.returned), [null,250,null]);
});
