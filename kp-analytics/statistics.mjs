import {joinHistory, pair, statisticsFacts} from "./history.mjs";

export const RANKS = ["SS", "S", "A", "B"];
export const TICKETS = ["ワイド", "2車複", "2車単"];
const dayMs = 86400000;
const iso = value => new Date(value).toISOString().slice(0, 10);
const dateTime = day => Date.parse(day + "T00:00:00Z");
const validDate = day => /^\d{4}-\d{2}-\d{2}$/.test(day) &&
  Number.isFinite(dateTime(day)) && iso(dateTime(day)) === day;

export function dateRange(from, to) {
  if (!validDate(from) || !validDate(to)) return [];
  const start = dateTime(from), count = (dateTime(to) - start) / dayMs + 1;
  return count >= 1 && count <= 93 ? Array.from({length: count}, (_, index) => iso(start + index * dayMs)) : [];
}

export function periodKey(day, period) {
  if (period === "month") return day.slice(0, 7);
  const start = dateTime(day);
  const weekday = new Date(start).getUTCDay();
  return iso(start - ((weekday + 6) % 7) * dayMs);
}

function canonical(value) {
  if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
  if (value && typeof value === "object") return "{" + Object.keys(value).sort()
    .map(key => JSON.stringify(key) + ":" + canonical(value[key])).join(",") + "}";
  return JSON.stringify(value);
}

export function chooseResults(rows) {
  const grouped = new Map();
  for (const row of rows) {
    const key = row.venue_code + "/" + row.race_number;
    if (!grouped.has(key)) grouped.set(key, []);
    grouped.get(key).push(row);
  }
  return [...grouped.values()].map(group => {
    const unique = [...new Map(group.map(row => [canonical(row), row])).values()];
    const revisions = unique.map(row => ({row, id: row.revision ?? 1, previous: row.supersedes_revision ?? null}))
      .sort((a, b) => a.id - b.id);
    const valid = revisions.every((item, index) =>
      item.id === index + 1 && item.previous === (index === 0 ? null : index) &&
      (index === 0 || Date.parse(item.row.captured_at) >= Date.parse(revisions[index - 1].row.captured_at)));
    return valid ? revisions.at(-1).row : {...group[0], status: "revision_conflict"};
  });
}

const yen = amount => Number.isSafeInteger(amount) && amount >= 0;
function officialPayout(ticket, row) {
  if (ticket.outcome === "miss") return 0;
  if (!["hit", "refund"].includes(ticket.outcome)) return null;
  const ordered = ticket.kind === "2車単";
  const selected = pair(ticket.cars, ordered);
  const matched = row.result.payouts.find(p => p.kind === ticket.kind && pair(p.cars, ordered) === selected);
  return yen(matched?.yen) ? matched.yen : null;
}

export function collectStatistics(day, pre, results, detailsApproved) {
  const rows = joinHistory(day, pre, chooseResults(results), detailsApproved);
  return rows.flatMap(row => {
    const facts = statisticsFacts([row]);
    const basis = {race_date: day, race_key: row.id, rank: row.score?.rank ?? null,
      bank_adjustment: Number.isFinite(row.pre?.analysis?.bank_adjustment) ? row.pre.analysis.bank_adjustment : null,
      score: row.score?.score ?? null, model_id: row.model?.name ?? null,
      model_version: row.model?.version ?? null, result_state: row.state,
      result_revision: row.result?.revision ?? 1,
      revision_conflict: row.result?.status === "revision_conflict"};
    if (!facts.length) return [{...basis, ticket_type: null, outcome: null}];
    const seen = new Set();
    return facts.map((fact, index) => {
      const ticket = row.tickets[index];
      const combo = pair(ticket.cars, ticket.kind === "2車単");
      const id = combo && ticket.kind + "/" + combo;
      const duplicate = id && seen.has(id);
      if (id) seen.add(id);
      return {...basis, ...fact, duplicate_ticket: Boolean(duplicate), payout: officialPayout(ticket, row)};
    });
  });
}

function category(row) {
  if (row.duplicate_ticket) return "duplicate_ticket";
  if (row.revision_conflict) return "revision_conflict";
  if (row.result_state !== "final") return row.result_state;
  if (!row.ticket_type) return "missing_ticket";
  if (!RANKS.includes(row.rank)) return "rank_outside";
  if (!row.model_id || !row.model_version || !Number.isFinite(row.score)) return "missing_score_metadata";
  if (row.outcome === "refund") return "refund";
  if (!["hit", "miss"].includes(row.outcome)) return "unresolved_ticket";
  return null;
}

export function policyReady(policy) {
  return policy?.status === "approved" && policy.unit_yen === 100 &&
    typeof policy.id === "string" && Boolean(policy.id.trim()) &&
    typeof policy.version === "string" && Boolean(policy.version.trim()) &&
    typeof policy.effective_from === "string" && validDate(policy.effective_from);
}

// Per ticket (one combination), as before. A policy with rank_stakes buys by rank instead of by ticket type.
function stake(policy, kind, day, rank) {
  const amount = policy?.rank_stakes ? policy.rank_stakes[rank] : policy?.stakes?.[kind];
  return policyReady(policy) && day >= policy.effective_from &&
    yen(amount) && amount > 0 && amount % 100 === 0 ? amount : null;
}

function measures(rows, policy) {
  let eligible = 0, hits = 0, refunds = 0, incomplete = false;
  let wager = 0n, returned = 0n;
  const scores = new Map();
  const excluded = {};
  for (const row of rows) {
    const reason = category(row);
    if (reason) excluded[reason] = (excluded[reason] ?? 0) + 1;
    if (reason === "refund") refunds++;
    if (reason) continue;
    eligible++;
    if (row.outcome === "hit") hits++;
    scores.set(row.race_date + "/" + row.race_key, row.score);
    const amount = stake(policy, row.ticket_type, row.race_date, row.rank);
    if (amount === null || !yen(row.payout)) {
      incomplete = true;
      continue;
    }
    wager += BigInt(amount);
    returned += BigInt(row.payout) * BigInt(amount / 100);
  }
  return {
    eligible, hits, refunds, excluded,
    wager: incomplete || !eligible ? null : wager,
    returned: incomplete || !eligible ? null : returned,
    hitRate: eligible ? 100 * hits / eligible : null,
    averageScore: scores.size ? [...scores.values()].reduce((sum, score) => sum + score, 0) / scores.size : null,
    returnRate: incomplete || wager === 0n ? null : 100 * Number(returned) / Number(wager),
  };
}

const overall = row => row.ticket_type === "ワイド" || row.ticket_type === "2車複";
const ranked = row => RANKS.includes(row.rank);

export function summarize(facts, days, period, {model = "", version = ""} = {}, policy) {
  const selected = facts.filter(row => (!model || row.model_id === model) &&
    (!version || row.model_version === version));
  const overallRows = selected.filter(row => overall(row) && ranked(row));
  const exacta = selected.filter(row => row.ticket_type === "2車単" && ranked(row));
  const periods = new Map(days.map(day => [periodKey(day, period), {overall: [], exacta: []}]));
  for (const row of overallRows) periods.get(periodKey(row.race_date, period))?.overall.push(row);
  for (const row of exacta) periods.get(periodKey(row.race_date, period))?.exacta.push(row);
  return {
    overall: measures(overallRows, policy),
    research: measures(exacta, policy),
    ranks: RANKS.map(rank => ({label: rank, ...measures(overallRows.filter(row => row.rank === rank), policy)})),
    tickets: TICKETS.map(kind => ({label: kind, ...measures(selected.filter(row => row.ticket_type === kind), policy)})),
    trend: [...periods].map(([key, rows]) => ({
      key, overall: measures(rows.overall, policy).returnRate, exacta: measures(rows.exacta, policy).returnRate,
    })),
    exclusions: measures(selected, policy).excluded,
  };
}


export function backDataSummary(facts, policy, version) {
  const selected = facts.filter(row => ranked(row) && row.model_version === version);
  const summarizeGroup = (rows, kind) => ({
    races: new Set(rows.map(row => row.race_date + "/" + row.race_key)).size,
    ...measures(rows.filter(kind ? row => row.ticket_type === kind : overall), policy),
  });
  return {
    ranks: RANKS.map(rank => {
      const rows = selected.filter(row => row.rank === rank);
      return {rank, ...summarizeGroup(rows), tickets: TICKETS.slice(0, 2).map(kind =>
        ({kind, ...summarizeGroup(rows.filter(row => row.ticket_type === kind), kind)}))};
    }),
    models: Object.fromEntries([...new Set(selected.map(row => row.model_id).filter(Boolean))].map(id =>
      [id, summarizeGroup(selected.filter(row => row.model_id === id))])),
  };
}

export function backTrend(facts, days, policy, version, filters) {
  const key = day => filters.period === "day" ? day : periodKey(day, filters.period);
  const groups = new Map(days.map(day => [key(day), []]));
  for (const row of facts) {
    if (!ranked(row) || row.model_version !== version ||
        (filters.rank && filters.rank !== row.rank) ||
        (filters.model && filters.model !== row.model_id) ||
        (filters.bank === "known" && !Number.isFinite(row.bank_adjustment)) ||
        (filters.bank === "unknown" && Number.isFinite(row.bank_adjustment)) ||
        (["negative","zero","positive"].includes(filters.bank) &&
          (!Number.isFinite(row.bank_adjustment) ||
           filters.bank !== (row.bank_adjustment < 0 ? "negative" : row.bank_adjustment > 0 ? "positive" : "zero"))) ||
        (filters.ticket && row.ticket_type !== filters.ticket)) continue;
    groups.get(key(row.race_date))?.push(row);
  }
  return [...groups].map(([period, rows]) => {
    const measure = measures(rows.filter(overall), policy);
    const count = new Set(rows.map(row => row.race_date + "/" + row.race_key)).size;
    return {period, count: count || null, hit: measure.hitRate, returned: measure.returnRate,
      balance: measure.wager == null ? null : Number(measure.returned - measure.wager)};
  });
}
