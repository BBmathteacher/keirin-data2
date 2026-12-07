import {escape, time} from "./daily.mjs";
import {policyReady, summarize} from "./statistics.mjs";

const NOTE = "※全体回収率はB〜SSのワイド・二車複の回収率を指す。";
const percentages = value => Number.isFinite(value) ? value.toFixed(1) + "%" : "–";
const score = value => Number.isFinite(value) ? value.toFixed(2) : "–";
const labels = {
  pending: "未確定", unlinked: "照合不能", cancelled: "開催中止", revision_conflict: "結果訂正版の競合", duplicate_ticket: "買い目重複",
  missing_ticket: "買い目なし", rank_outside: "対象ランク外", missing_score_metadata: "採点・モデル情報欠損",
  refund: "返還（回収率・的中率から除外）", unresolved_ticket: "券種の判定保留",
};
const stateText = {
  disabled: "統計データの公開接続は準備中です。", idle: "期間を指定して集計してください。",
  loading: "統計データを取得中です。", failed: "一部または全部のデータを取得できませんでした。",
  invalid: "開始日から終了日まで1〜93日で指定してください。",
};

function options(items, selection) {
  return '<option value="">すべて</option>' + items.map(item =>
    '<option value="' + escape(item) + '"' + (item === selection ? " selected" : "") + '>' + escape(item) + "</option>").join("");
}

function table(title, rows) {
  const headers = ["区分", "回収率", "的中率", "対象件数", "的中件数", "平均スコア"];
  return '<section class="panel stats-panel"><h2>' + title +
    '</h2><div class="tablewrap"><table><thead><tr>' +
    headers.map(head => '<th scope="col">' + head + "</th>").join("") + '</tr></thead><tbody>' +
    rows.map(row => '<tr><th scope="row">' + escape(row.label) + '</th>' +
      [percentages(row.returnRate), percentages(row.hitRate), row.eligible, row.hits, score(row.averageScore)]
        .map(value => '<td>' + value + '</td>').join("") + "</tr>").join("") + '</tbody></table></div></section>';
}

function trendChart(trend, period) {
  const scale = Math.max(100, ...trend.flatMap(row => [row.overall ?? 0, row.exacta ?? 0]));
  const zeroGuide = 100 / scale * 100;
  const bar = (value, variant, label) => '<div class="stats-bar-row"><span class="stats-bar-label">' +
    label + '</span><div class="stats-track" style="--guide:' + zeroGuide + '%">' +
    (Number.isFinite(value) ? '<span class="stats-bar ' + variant + '" style="width:' + value / scale * 100 + '%"></span>' : '') +
    '</div><strong>' + percentages(value) + '</strong></div>';
  return '<section class="panel stats-panel"><h2>回収率の推移</h2><p class="muted">縦線は100%' +
    (period === "week" ? " ／ 日付は週の開始日（月曜）" : " ／ 暦月ごと") + '</p><ol class="stats-chart">' +
    trend.map(row => '<li><h3>' + escape(row.key) + '</h3>' +
      bar(row.overall, "stats-overall", "全体") + bar(row.exacta, "stats-exacta", "二車単（研究）") + '</li>').join("") +
    '</ol></section>';
}

function exclusions(audit) {
  const entries = Object.entries(audit);
  const total = entries.reduce((sum, [, value]) => sum + value, 0);
  return '<section class="panel stats-panel"><h2>集計対象外・除外理由</h2><p>対象外 ' + total +
    '件</p><p class="muted">券種の判定単位。買い目がない場合はレース単位。</p>' +
    (entries.length ? '<dl class="stats-exclusions">' + entries.map(([reason, count]) =>
      '<div><dt>' + (labels[reason] ?? "その他") + '</dt><dd>' + count + '件</dd></div>').join("") + '</dl>' :
      '<p class="muted">該当なし</p>') + '</section>';
}

export function statisticsView(state, filters, facts, days, updatedAt, policy, absentDays = 0) {
  const models = [...new Set([filters.model, ...facts.map(fact => fact.model_id)].filter(Boolean))].sort();
  const versions = [...new Set([filters.version, ...facts.map(fact => fact.model_version)].filter(Boolean))].sort();
  const form = '<section class="panel stats-panel"><h1>統計データ</h1><form id="statistics-filters" class="filters">' +
    '<label>開始日<input type="date" name="from" required value="' + escape(filters.from) + '"></label>' +
    '<label>終了日<input type="date" name="to" required value="' + escape(filters.to) + '"></label>' +
    '<label>集計単位<select name="period"><option value="week"' + (filters.period === "week" ? " selected" : "") +
    '>週別</option><option value="month"' + (filters.period === "month" ? " selected" : "") + '>月別</option></select></label>' +
    '<label>採用モデル<select name="model">' + options(models, filters.model) + '</select></label>' +
    '<label>モデル版<select name="version">' + options(versions, filters.version) + '</select></label>' +
    '<button type="submit" class="race-open"' + (state === "disabled" ? " disabled" : "") + '>集計</button></form>' +
    '<p>' + NOTE + '</p></section>';
  if (state !== "ready") return form + '<p class="empty" role="status">' + stateText[state] + '</p>';
  const summary = summarize(facts, days, filters.period, filters, policy);
  const freshness = updatedAt ? time(updatedAt) : "未登録";
  return form + '<section class="panel stats-panel" aria-label="集計範囲"><p role="status">集計対象期間 ' +
    escape(days[0]) + ' ～ ' + escape(days.at(-1)) + ' JST ／ データ更新日時 ' + freshness +
    ' ／ データ未登録日 ' + absentDays + '日</p>' +
    (!policyReady(policy) ? '<p class="muted">承認済みの仮想購入条件・版・適用開始日を確認できないため、回収率は「–」です。</p>' : '') +
    '</section>' + table("全体と独立研究", [{label:"全体", ...summary.overall},
      {label:"二車単（研究）", ...summary.research}]) +
    trendChart(summary.trend, filters.period) + table("ランク別（ワイド・二車複）", summary.ranks) +
    table("券種別", summary.tickets) + exclusions(summary.exclusions);
}
