import assert from "node:assert/strict";
import test from "node:test";
import {raceCards} from "./race-cards.mjs";
import {racePreferences, raceState, shiftDate} from "./race-display.mjs";

test("race phase is based on official result or scheduled start", () => {
  const start = "2026-12-05T10:40:00+09:00";
  assert.equal(raceState(start, null, Date.parse(start)-1000)[0], "upcoming");
  assert.equal(raceState(start, null, Date.parse(start)+1000)[0], "waiting");
  assert.equal(raceState(start, "final", Date.parse(start)+1000)[0], "final");
  assert.equal(raceState(start, "revision_conflict", Date.parse(start)+1000)[0], "waiting");
  assert.equal(raceState(start, "cancelled")[0], "cancelled");
});
test("civil date and preferences retain only approved values", () => {
  assert.equal(shiftDate("2024-03-01", -1), "2024-02-29");
  assert.equal(shiftDate("2026-02-29", 0), null);
  assert.deepEqual(racePreferences({tab:2,rank:"outside",order:"venue",user:"private"}),
    {tab:2,rank:"all",order:"venue"});
});
test("same unordered combination combines display while leaving tickets untouched", () => {
  const analysis = {schema_version:"3", publication_status:"approved_official_analysis_v1", score_100:81,
    model:{name:"s_escape",version:"3.0"}, tickets:[
      {kind:"ワイド",cars:[2,1]},{kind:"2車複",cars:[1,2]},{kind:"2車複",cars:[2,3]}]};
  const race = {venue_code:"45",venue_name:"豊橋",race_number:6,scheduled_start_at:"2026-12-05T12:00:00+09:00",
    analysis, scoring:{status:"official_scored",final_score_allowed:true,score:92,rank:"A",scored_at:"2026-12-05T11:00:00+09:00"}};
  const html = raceCards({races:[race],state:"ready",resultStates:new Map([["45/6","final"]])},"",true);
  assert.match(html,/結果確定/);
  assert.match(html,/S級 逃げ/);
  assert.match(html,/ワイド・二車複/);
  assert.match(html,/<strong>2車複<\/strong>/);
  assert.equal(analysis.tickets.length,3);
});
