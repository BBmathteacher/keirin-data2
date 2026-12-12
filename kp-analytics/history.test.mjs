import test from 'node:test';
import assert from 'node:assert/strict';
import {joinHistory, statisticsFacts, filterHistory, ticketOutcome, historyView} from './history.mjs';

const day = '2026-12-05';
const captured = day + 'T09:00:00+09:00';
const race = {venue_code: '28', venue_name: '立川', race_number: 6, grade: 'A3',
  scheduled_start_at: day + 'T10:40:00+09:00', captured_at: captured,
  scoring: {status: 'official_scored', final_score_allowed: true, score: 0, rank: 'A', scored_at: captured},
  analysis: {schema_version: '1', publication_status: 'approved_official_analysis_v1',
    model: {name: 'test', version: '2.2'}, riders: [1,2,3].map(car_number => ({car_number})),
    tickets: [{kind:'ワイド',cars:[2,1]}, {kind:'2車複',cars:[2,3]}, {kind:'2車単',cars:[1,2]}]}};
const result = {venue_code:'28', race_number:6, status:'final', captured_at: day + 'T12:00:00+09:00',
  places: [{car_number:1,place:1,status:'placed'}, {car_number:2,place:1,status:'placed'},
    {car_number:3,place:null,status:'disqualified'}],
  payouts: [{kind:'ワイド',cars:[1,2],yen:0,status:'ok'}, {kind:'2車複',cars:[2,3],yen:100,status:'refund'},
    {kind:'2車単',cars:[2,1],yen:200,status:'ok'}], complete_ticket_types:['2車単']};

test('three tickets settle independently, ordered exacta and symmetric wide', () => {
  const [row] = joinHistory(day,[race],[result],true);
  assert.equal(row.state, 'final');
  assert.deepEqual(row.tickets.map(t => t.outcome), ['hit','refund','miss']);
  assert.equal(ticketOutcome({kind:'2車単',cars:[2,1]},result,'final'),'hit');
  assert.equal(ticketOutcome({kind:'2車複',cars:[3,2]},result,'final'),'refund');
  assert.equal(ticketOutcome({kind:'2車複',cars:[1,3]},result,'final'),'unknown');
});

test('incomplete payout or unresolved refund never creates a losing ticket', () => {
  const incomplete = {...result, payouts:[...result.payouts, {kind:'2車単',cars:null,status:'refund'}]};
  assert.equal(ticketOutcome({kind:'2車単',cars:[1,2]},incomplete,'final'),'unknown');
  const withdrawn = {...result, places:result.places.map(row => row.car_number === 2 ?
    {...row, status:'withdrawn',place:null} : row)};
  assert.equal(ticketOutcome({kind:'2車単',cars:[1,2]},withdrawn,'final'),'unknown');
});

test('missing, cancelled, early results and mismatched cars cannot be losses', () => {
  const samples = [[], [{...result,status:'cancelled',places:[]}], [{...result,captured_at:captured}],
    [{...result,places:result.places.slice(0,2)}]];
  assert.deepEqual(samples.map(items => joinHistory(day,[race],items,true)[0].state),
    ['pending','cancelled','unlinked','unlinked']);
  for (const items of samples) assert.ok(joinHistory(day,[race],items,true)[0].tickets.every(t => t.outcome !== 'miss'));
  assert.equal(joinHistory(day,[],[result],true)[0].state,'unlinked');
});

test('results leave frozen scores unchanged, and statistics keep independent dimensions', () => {
  const original = JSON.stringify(race);
  const rows = joinHistory(day,[race],[result],true);
  const facts = statisticsFacts(rows);
  assert.equal(JSON.stringify(race), original);
  assert.deepEqual(facts.map(f => [f.week_start,f.month,f.rank,f.model_version,f.aggregation_scope]), [
    ['2026-11-30','2026-12','A','2.2','overall_candidate'],
    ['2026-11-30','2026-12','A','2.2','overall_candidate'],
    ['2026-11-30','2026-12','A','2.2','exacta_research']]);
  assert.ok(facts.every(f => !('yen' in f) && !('stake' in f)));
  assert.equal(filterHistory(rows,{venue:'28',grade:'A3',rank:'A',model:'test · 2.2'}).length,1);
  assert.equal(filterHistory(rows,{model:'test · 2.1'}).length,0);
});

test('winning technique: shown when published, 欠損 only for a winner without it', () => {
  const places = [{car_number:1,place:1,status:'placed',technique:'捲'}, {car_number:2,place:2,status:'placed',technique:'マ'},
    {car_number:3,place:3,status:'placed',technique:null}];
  const html = historyView('ready', day, joinHistory(day,[race],[{...result, places}],true), {});
  assert.ok(html.includes('1番車　決まり手 捲') && html.includes('2番車　決まり手 マ'));
  assert.ok(html.includes('3番車</li>') && !html.includes('決まり手 欠損'));
  const missing = historyView('ready', day, joinHistory(day,[race],[{...result, places:[{...places[0], technique:null}]}],true), {});
  assert.ok(missing.includes('1番車　決まり手 欠損'));
});

test('administrator merge: internal rows, approved analysis kept, source detail attached', async () => {
  const {mergeAdmin} = await import('./daily.mjs');
  const approved = {state:'ready', races:[{venue_code:'28', race_number:6, analysis:{x:1}}]};
  const internal = {state:'ready', races:[{venue_code:'28', race_number:5, capture_id:'capture-5'}, {venue_code:'28', race_number:6}]};
  const detail = {state:'ready', races:[{venue_code:'28', race_number:5, capture_id:'capture-5', riders:[]}]};
  const merged = mergeAdmin(approved, internal, detail);
  assert.deepEqual(merged.races.map(r => [r.race_number, Boolean(r.analysis), Boolean(r.source_detail)]),
    [[5,false,true],[6,true,false]]);
  assert.deepEqual(mergeAdmin(approved, {state:'empty'}, {state:'empty'}).races, approved.races);
});

test('administrators see unapproved races by venue and internal score, never judged or counted', () => {
  const internal = [{venue_code:'28', venue_name:'立川', race_number:7, grade:'A1', model_id:'a12_makuri',
      scheduled_start_at: day + 'T11:10:00+09:00', captured_at: captured,
      scoring:{status:'internal_scored', score:61, rank:'ランク外', scored_at: captured}},
    {venue_code:'28', venue_name:'立川', race_number:8, scheduled_start_at: day + 'T11:40:00+09:00',
      scoring:{status:'unscored', reason:'race_type_unknown', missing:[]}},
    {...race, scoring:{status:'internal_scored', score:1, rank:'B', scored_at: captured}}];
  const results = [result, {...result, race_number:7}, {...result, race_number:8}];
  const rows = joinHistory(day,[race],results,true,internal);
  assert.deepEqual(rows.map(r => [r.id, r.state, r.internal, r.tickets.length]),
    [['28/6','final',false,3], ['28/7','outside',true,0], ['28/8','outside',true,0]]);
  assert.equal(rows[0].score.state, '正式採点済み');
  assert.equal(statisticsFacts(rows).length, 3);
  const html = historyView('ready', day, rows, {});
  assert.match(html, /立川 7R<\/strong><span class="history-status">公開対象外/);
  assert.match(html, /内部採点（未承認）：61/);
  assert.match(html, /採用モデル a12_makuri/);
  assert.match(html, /立川 8R[\s\S]*?<p>未採点<\/p>/);
  assert.match(html, /立川 8R[\s\S]*?ランク 未採点 ｜ 採用モデル 未採点/);
  assert.doesNotMatch(html, /場コード|照合不能/);
  assert.equal(filterHistory(rows, {rank:'ランク外'}).length, 1);
  // Viewers keep the previous behaviour: a result without an approved race stays unlinked.
  assert.equal(joinHistory(day,[race],results,true).find(r => r.id === '28/7').state, 'unlinked');
});
