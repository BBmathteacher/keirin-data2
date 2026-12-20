import test from 'node:test';
import assert from 'node:assert/strict';
import {dashboard, operations, tasksView, settingsView, latestRuns} from './admin-dashboard.mjs';

const run = (label, extra = {}) => ({run_id: label + '-1', label, mode: 'prerace', target_date: '2026-12-10',
  started_at: '2026-12-09T22:20:00Z', finished_at: '2026-12-09T22:50:00Z', seconds: 1800, result: 'ok',
  collection: {target_races: 20, saved: 18, failed: 2, success_rate: 0.9},
  scoring: {scored: 15, unscored: 3, ranks: {SS: 0, S: 1, A: 2, B: 3, 'ランク外': 9}},
  results: null, errors: [], schedule_enabled: false,
  stages: [{stage: 'collect', state: 'ok', started_at: '2026-12-09T22:21:00Z', finished_at: '2026-12-09T22:23:30Z', seconds: 150},
           {stage: 'prerace/score', state: 'failed', started_at: '2026-12-09T22:24:10Z', finished_at: '2026-12-09T22:25:00Z', seconds: 50}],
  firebase: {status: 'connected', bank_versions_read: 'ok'},
  versions: {scoring: '3.0', bank_used: {'2026-12-men': 15}, bank_available: ['2026-12']}, ...extra});
const stored = {schema: 'operations_v1', updated_at: '2026-12-09T22:51:00Z', runs: [
  run('night', {mode: 'results', target_date: '2026-12-09', started_at: '2026-12-09T16:10:00Z', scoring: null,
    results: {races: 7}, versions: {scoring: '3.0', bank_used: null, bank_available: null},
    errors: [{stage: 'settle/results_production', state: 'failed', kind: 'stage_failed'}], result: 'failed'}),
  run('morning'), run('morning', {run_id: 'old', target_date: '2026-12-09'})]};
const data = {operations: stored, ledgers: {corrections: [], policies: []}};

test('production records are read from the stored JSON text; another shape is not trusted', () => {
  assert.deepEqual(operations({payload: JSON.stringify(stored), sha256: 'x'}), stored);
  assert.deepEqual(operations({payload: '{bad'}), {schema: 'unreadable'});
  assert.deepEqual(operations({payload: '{"schema":"other"}'}), {schema: 'unreadable'});
  const legacy = {stages: {}};
  assert.equal(operations(legacy), legacy);
});

test('dashboard shows the measured counts of the latest morning, noon and night runs', () => {
  assert.deepEqual(latestRuns(stored).map(r => r.run_id), ['morning-1', 'night-1']);
  const html = dashboard('ready', data, 'uid', '', false, false);
  assert.match(html, /自動スケジュール：日次 無効（.+の実行時点） ／ 月次 未取得/);
  assert.match(html, /<th scope="col">朝（モーニング・デイ）<\/th><th scope="col">夜（結果取得）<\/th>/);
  assert.match(html, /<td>収集対象レース数<\/td><td>20<\/td>/);
  assert.match(html, /<td>取得成功率<\/td><td>90.0%<\/td>/);
  assert.match(html, /<td>未採点数<\/td><td>3<\/td><td>対象外<\/td>/);
  assert.match(html, /<td>ランク別 ランク外<\/td><td>9<\/td>/);
  assert.match(html, /<td>確定結果（保存対象）<\/td><td>対象外<\/td><td>7<\/td>/);
  assert.match(html, /<td>結果保存<\/td><td>失敗<\/td><td>処理失敗<\/td>/);
  assert.match(html, /<td>採点バージョン<\/td><td>Ver.3.0<\/td>/);
  assert.match(html, /2026-12-men（15件）/);
  assert.match(html, /<td>Firebase（最新実行の書込）<\/td><td>接続済み<\/td>/);
  assert.match(html, /<td>収集<\/td><td><span class="run-badge run-good">成功<\/span><\/td>[^]*?<td>150 秒<\/td>/);
  // Production is read only: no registration form, no approval buttons.
  assert.doesNotMatch(html, /admin-register|data-admin-approve/);
  assert.match(html, /本番では閲覧のみです。/);
});

test('without a run record nothing is invented', () => {
  const html = dashboard('ready', {operations: null, ledgers: {corrections: [], policies: []}}, 'uid', '', false, false);
  assert.match(html, /実行記録なし/);
  assert.match(html, /自動スケジュール：日次 未取得 ／ 月次 未取得/);
  assert.doesNotMatch(html, /\d+ 秒|Ver\.3/);
  assert.match(settingsView('ready', {operations: null}, 'u1'), /<td>採点バージョン<\/td><td>未取得<\/td>/);
});

test('task and settings pages are connected to the stored runs, read only', () => {
  const tasks = tasksView('ready', data);
  assert.match(tasks, /<h1>タスク管理<\/h1>/);
  assert.match(tasks, /04:37 起動・06:20 収集開始 モーニング・デイ データ収集・採点　<span class="muted">最終 .+ 成功/);
  assert.match(tasks, /11:17 起動・12:30 収集開始 ナイター・ミッドナイト データ収集・採点（13:00 公開目標）　<span class="muted">最終 実行記録なし/);
  assert.match(tasks, /<td>夜（結果取得）<\/td><td>2026-12-09<\/td>/);
  assert.equal((tasks.match(/<tr><td>(朝|夜)/g) ?? []).length, 3);
  const settings = settingsView('ready', data, 'abc');
  assert.match(settings, /閲覧のみ。設定の変更は承認制です。/);
  assert.match(settings, /<td>自動スケジュール（日次 KR_DAILY_SCHEDULE_ENABLED）<\/td><td>無効（/);
  assert.match(settings, /<td>バンク補正バージョン（取得済み）<\/td><td>2026-12<\/td>/);
  assert.doesNotMatch(settings, /<input|<button/);
  assert.match(tasksView('denied', null), /管理領域の読取権限がありません。/);
});

test('monthly update and backfill runs show their counts, schedule time and Actions run id', () => {
  const monthly = {run_id: '9-1', actions_run: '9', label: 'monthly', mode: 'bank_build', target_date: '2027-01',
    started_at: '2027-01-01T01:30:00Z', finished_at: '2027-01-01T01:31:00Z', seconds: 60, result: 'ok',
    scheduled_for: '2027-01-01T09:17:00+09:00', errors: [], stages: [], schedule_enabled: true,
    bank: {days: 0, saved: 0, skipped_duplicate: 0, planned: 0, failed: 0, build: {build: 'built', month: '2027-01', stored: 'saved'}}};
  const backfill = {run_id: '8-1', actions_run: '8', label: 'backfill', mode: 'bank_backfill', target_date: '2026-12-09',
    started_at: '2026-12-12T01:00:00Z', finished_at: '2026-12-12T01:10:00Z', seconds: 600, result: 'ok',
    scheduled_for: null, errors: [], stages: [], schedule_enabled: false,
    bank: {days: 3, saved: 2, skipped_duplicate: 1, planned: 0, failed: 0, build: null}};
  const daily = run('morning', {actions_run: '7', scheduled_for: '2026-12-10T06:37:00+09:00',
    collection: {target_races: 20, saved: 18, failed: 2, success_rate: 0.9, skipped_started: 4},
    storage: {internal: {saved: 15, skipped_duplicate: 3, planned: 0, other: 0}, approved: {saved: 2, skipped_duplicate: 0, planned: 0, other: 0}}});
  const ops = {schema: 'operations_v1', updated_at: '2027-01-01T01:31:00Z', runs: [monthly, backfill, daily]};
  const html = dashboard('ready', {operations: ops, ledgers: {corrections: [], policies: []}}, 'uid', '', false, false);
  assert.match(html, /自動スケジュール：日次 無効（.+） ／ 月次 有効（/);
  assert.match(html, /<th scope="col">朝（モーニング・デイ）<\/th><th scope="col">月次バンク補正更新<\/th><th scope="col">過去データ補完<\/th>/);
  assert.match(html, /<td>発走済み除外数<\/td><td>4<\/td>/);
  assert.match(html, /<td>Firebase保存件数<\/td><td>17<\/td><td>0<\/td><td>2<\/td>/);
  assert.match(html, /<td>重複防止スキップ件数<\/td><td>3<\/td><td>0<\/td><td>1<\/td>/);
  assert.match(html, /<td>月次版の作成<\/td><td>対象外<\/td><td>built（saved）<\/td>/);
  assert.match(html, /actions\/runs\/9"/);
  assert.match(html, /<td>予定時刻<\/td><td>2026\/12\/10 06:37 JST<\/td><td>2027\/01\/01 09:17 JST<\/td><td>手動<\/td>/);
  const tasks = tasksView('ready', {operations: ops});
  assert.match(tasks, /毎月1日 09:17 月次バンク補正更新　<span class="muted">最終 .+ 成功/);
  assert.match(tasks, /手動 過去データ補完　<span class="muted">最終 .+ 成功/);
  assert.match(settingsView('ready', {operations: ops}, 'u'), /KR_V30_BANK_MONTHLY_ENABLED）<\/td><td>有効（/);
});
