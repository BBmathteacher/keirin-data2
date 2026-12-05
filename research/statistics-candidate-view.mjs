// Preview adapter for the existing statistics panel styles. No network or official data writes.
const tickets = {
  wide: "ワイド",
  quinella: "2車複",
  exacta_forward: "2車単（主役→相手）",
  exacta_reverse: "2車単（相手→主役）",
};
const percent = value => Number.isFinite(value) ? value.toFixed(1) + "%" : "–";
const score = value => Number.isFinite(value) ? value.toFixed(2) : "–";

export function renderResearchStatistics(data, condition, model, ticket) {
  if (data?.series !== "research_backtest" || data.official_statistics_eligible !== false ||
      !Object.hasOwn(tickets, ticket) || !Object.hasOwn(data.conditions ?? {}, condition) ||
      !Object.hasOwn(data.conditions[condition], model)) {
    throw new Error("Expected an isolated research statistics candidate");
  }
  const section = data.conditions[condition][model];
  const rows = section.rows.filter(row => row.ticket === ticket);
  if (rows.length !== 20) throw new Error("Expected exactly 20 score bands");
  const body = rows.map((row, index) => {
    const lower = 5 * index;
    const label = lower + "〜" + (lower + 5) + (index === 19 ? "" : "未満");
    const values = [percent(row.returnRate), percent(row.hitRate), score(row.eligible) === "–" ? "–" : row.eligible,
      score(row.hits) === "–" ? "–" : row.hits, score(row.averageScore)];
    return "<tr><th scope=\"row\">" + label + "</th>" +
      values.map(value => "<td>" + value + "</td>").join("") + "</tr>";
  }).join("");
  const label = condition === "ordinary" ? "通常条件" : "参考条件（競り未確認時は競りなしを仮定）";
  return '<section class="panel stats-panel"><h2>研究バックテスト ' + tickets[ticket] +
    '</h2><p>品質B ／ ' + label + '</p><div class="tablewrap"><table>' +
    '<thead><tr><th scope="col">区分</th><th scope="col">回収率</th><th scope="col">的中率</th>' +
    '<th scope="col">対象件数</th><th scope="col">的中件数</th><th scope="col">平均スコア</th></tr></thead>' +
    '<tbody>' + body + '</tbody></table></div></section>';
}
