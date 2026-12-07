import test from "node:test";
import assert from "node:assert/strict";
import {chooseResults, collectStatistics, dateRange, periodKey, summarize} from "./statistics.mjs";

const dates = ["2026-11-29", "2026-11-30", "2026-12-01"];
const policy = {status: "approved", id: "fixture", version:"test", effective_from:"2026-11-29", unit_yen:100, stakes: {"ワイド":100,"2車複":200,"2車単":100}};
const fact = (race_date, race_key, rank, score, ticket_type, outcome, payout, model_version="2.2") =>
  ({race_date,race_key,rank,score,ticket_type,outcome,payout,model_id:"fixture",model_version,result_state:"final"});
const facts = [
  fact(dates[0],"28/1","A",0,"ワイド","hit",300),
  fact(dates[1],"28/2","SS",90,"ワイド","miss",0),
  fact(dates[1],"28/2","SS",90,"2車複","refund",100),
  fact(dates[2],"28/3","B",60,"2車複","hit",300,"2.1"),
  fact(dates[2],"28/3","B",60,"2車単","hit",1200,"2.1"),
];

test("JST calendar keys cover Sunday, Monday, month, leap day and year boundaries", () => {
  assert.deepEqual(dateRange(dates[0],dates[2]),dates);
  assert.deepEqual(dates.map(date=>periodKey(date,"week")),["2026-11-23","2026-11-30","2026-11-30"]);
  assert.deepEqual(dates.map(date=>periodKey(date,"month")),["2026-11","2026-11","2026-12"]);
  assert.equal(periodKey("2027-01-01","week"),"2026-12-28");
  assert.deepEqual(dateRange("2028-02-28","2028-03-01"),["2028-02-28","2028-02-29","2028-03-01"]);
  assert.deepEqual(dateRange("2026-02-29","2026-03-02"),[]);
  assert.deepEqual(dateRange("2026-01-01","2026-05-01"),[]);
});

test("weighted overall, ranks, tickets and independent exacta match reference", () => {
  const s = summarize(facts,dates,"week",{},policy);
  assert.equal(s.overall.returnRate,225);
  assert.notEqual(s.overall.returnRate,175);
  assert.equal(s.research.returnRate,1200);
  assert.deepEqual(s.ranks.map(r=>[r.label,r.eligible,r.hits,r.averageScore]),
    [["SS",1,0,90],["S",0,0,null],["A",1,1,0],["B",1,1,60]]);
  assert.deepEqual(s.tickets.map(r=>r.returnRate),[150,300,1200]);
  assert.deepEqual(s.trend,[
    {key:"2026-11-23",overall:300,exacta:null},{key:"2026-11-30",overall:200,exacta:1200}]);
  assert.deepEqual(summarize(facts,dates,"month",{},policy).trend,[
    {key:"2026-11",overall:150,exacta:null},{key:"2026-12",overall:300,exacta:1200}]);
  assert.equal(s.overall.averageScore,50);
  assert.equal(s.overall.hitRate,200/3);
});

test("no assumed stakes or missing refund; zero is recognized and empty is null", () => {
  const noPolicy = summarize(facts,dates,"month");
  assert.equal(noPolicy.overall.returnRate,null);
  assert.equal(noPolicy.overall.hits,2);
  const missingRefund = facts.map(row=>row.outcome==="refund"?{...row,payout:null}:row);
  assert.equal(summarize(missingRefund,dates,"month",{},policy).overall.returnRate,225);
  const zero = summarize([facts[1]],dates,"week",{},policy).overall;
  assert.equal(zero.returnRate,0);
  assert.equal(zero.hitRate,0);
  assert.equal(summarize([],dates,"week",{},policy).overall.hitRate,null);
});

test("model and version filters keep histories separate; exclusions do not lose", () => {
  const excluded = ["pending","unlinked","cancelled"].map(result_state=>({...facts[0],result_state}));
  const s = summarize([...facts,...excluded],dates,"month",{model:"fixture",version:"2.2"},policy);
  assert.equal(s.overall.eligible,2);
  assert.equal(s.research.eligible,0);
  assert.deepEqual(s.exclusions,{refund:1,pending:1,unlinked:1,cancelled:1});
  assert.equal(summarize(facts,dates,"month",{model:"other"},policy).overall.eligible,0);
});

const baseResult = {venue_code:"28",race_number:1,status:"final",captured_at:"2026-11-29T12:00:00+09:00",
  places:[{car_number:1,place:1,status:"placed"},{car_number:2,place:2,status:"placed"},
    {car_number:3,place:3,status:"placed"}],
  payouts:[{kind:"ワイド",cars:[1,2],status:"ok",yen:300}],complete_ticket_types:["ワイド"]};
const corrected = {...baseResult,revision:2,supersedes_revision:1,captured_at:"2026-11-29T15:00:00+09:00",
  payouts:[{kind:"ワイド",cars:[2,3],status:"ok",yen:200}]};
const pre = {venue_code:"28",race_number:1,scheduled_start_at:"2026-11-29T10:00:00+09:00",
  captured_at:"2026-11-29T09:00:00+09:00",scoring:{status:"official_scored",final_score_allowed:true,
    score:0,rank:"A",scored_at:"2026-11-29T09:10:00+09:00"},analysis:{schema_version:"1",
    publication_status:"approved_official_analysis_v1",model:{name:"fixture",version:"2.2"},
    riders:[{car_number:1},{car_number:2},{car_number:3}],tickets:[{kind:"ワイド",cars:[1,2]}]}};

test("correction replaces only the settled result; exact retransmission is deduplicated", () => {
  assert.equal(chooseResults([corrected,baseResult,{...baseResult}]).length,1);
  const [row] = collectStatistics(dates[0],[pre],[baseResult,corrected,corrected],true);
  assert.equal(row.result_revision,2);
  assert.equal(row.outcome,"miss");
  assert.equal(row.score,0);
  assert.equal(row.payout,0);
  assert.equal(summarize([row],dates,"week",{},policy).overall.eligible,1);
  assert.equal(chooseResults([corrected])[0].status,"revision_conflict");
  assert.equal(chooseResults([baseResult,{...baseResult,payouts:[]}])[0].status,"revision_conflict");
  const [conflict] = collectStatistics(dates[0],[pre],[corrected],true);
  assert.equal(summarize([conflict],dates,"week",{},policy).exclusions.revision_conflict,1);
});

test("identical unordered tickets are counted once and refund never counts as a miss", () => {
  const duplicate = {...pre,analysis:{...pre.analysis,tickets:[...pre.analysis.tickets,{kind:"ワイド",cars:[2,1]}]}};
  const rows = collectStatistics(dates[0],[duplicate],[baseResult],true);
  const output = summarize(rows,dates,"week",{},policy);
  assert.equal(output.overall.eligible,1);
  assert.equal(output.overall.hits,1);
  assert.equal(output.exclusions.duplicate_ticket,1);
});

test("version and effective date are required for the whole return cohort", () => {
  for (const override of [{version:""},{effective_from:"2026-02-30"},{effective_from:"2026-11-30"}]) {
    const result = summarize(facts,dates,"month",{}, {...policy,...override}).overall;
    assert.equal(result.returnRate,null);
    assert.equal(result.hits,2);
  }
});

test("rank stakes: SS・S 2,000, A 1,000, B 500 yen per ticket; outside the ranks nothing is bought", () => {
  const byRank = {...policy, stakes: undefined, rank_stakes: {SS:2000, S:2000, A:1000, B:500}};
  const s = summarize([...facts, fact(dates[0],"28/9",null,40,"ワイド","hit",500)],dates,"week",{},byRank);
  assert.equal(s.overall.eligible,3);
  assert.equal(s.overall.returnRate,100*4500/3500);
  assert.equal(s.research.returnRate,1200);
  assert.deepEqual(s.ranks.map(r=>r.returnRate),[0,null,300,300]);
  assert.equal(s.tickets.find(t=>t.label==="2車単").returnRate,1200);
  assert.equal(s.exclusions.rank_outside,1);
});
