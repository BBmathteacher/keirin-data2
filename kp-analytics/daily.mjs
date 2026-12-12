// Read the public daily projection. Research archives are a separate contract.
const collection = "kr_analytics_daily_v1";
const ranks = ["SS", "S", "A", "B", "ランク外"];
export const labels = {loading: "開催データを取得中", empty: "本日のデータ未登録",
  missing: "開催データ欠損", network: "通信エラー", denied: "開催データの読み取り権限がありません",
  error: "開催データの読み取りエラー"};
const zone = "Asia/Tokyo";
const dateFormat = new Intl.DateTimeFormat("sv-SE", {timeZone: zone, dateStyle: "short"});
const timeFormat = new Intl.DateTimeFormat("ja-JP", {
  timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
export const escape = value => String(value).replace(/[&<>"']/g, ch =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[ch]);
export const text = value => typeof value === "string" && value.trim() ? escape(value) : "欠損";

function instant(value) {
  const date = typeof value?.toDate === "function" ? value.toDate() :
    typeof value === "string" && /T.*(?:Z|[+-]\d{2}:\d{2})$/.test(value) ? new Date(value) : null;
  return date instanceof Date && Number.isFinite(date.getTime()) ? date : null;
}

export function time(value) {
  const date = instant(value);
  return date ? timeFormat.format(date) + " JST" : "欠損";
}

export function today(now = new Date()) {
  return dateFormat.format(now);
}

// Viewer screens list only these ranks. Rank-outside and unscored races stay in the admin-only
// internal document (kr_admin_v1/internal_daily/days/{day}).
export const PUBLIC_RANKS = ["SS", "S", "A", "B"];
export const isPublicRace = race => {
  const score = officialScore(race);
  return score.state === "正式採点済み" && PUBLIC_RANKS.includes(score.rank);
};
const INTERNAL = {path: ["kr_admin_v1", "internal_daily", "days"], status: "internal_all_races_v1"};

export function readInternal(db, day, sdk) {
  return readDaily(null, day, sdk, {db, ...INTERNAL});
}

// Administrator only: rider figures and line forecasts of every captured race (decision 2A).
const SOURCE_DETAIL = {path: ["kr_admin_v1", "source_detail", "days"], status: "source_detail_v1"};
export function readSourceDetail(db, day, sdk) {
  return readDaily(null, day, sdk, {db, ...SOURCE_DETAIL});
}

// Administrator view of a day: approved races keep their analysis, every other race comes from the
// internal document, and each race carries its source detail when stored.
export function mergeAdmin(approved, internal, detail) {
  const key = race => race.venue_code + "/" + race.race_number;
  let result = approved;
  if (internal.state === "ready") {
    const published = new Map((approved.state === "ready" ? approved.races : []).map(r => [key(r), r]));
    const races = internal.races.map(r => published.get(key(r)) ?? r);
    for (const [id, race] of published) if (!races.some(r => key(r) === id)) races.push(race);
    result = {state: "ready", races, updatedAt: approved.updatedAt ?? internal.updatedAt};
  }
  if (result.state === "ready" && detail?.state === "ready") {
    const details = new Map(detail.races.map(r => [key(r), r]));
    const internalByKey = new Map((internal.races ?? []).map(r => [key(r), r]));
    const races = result.races.map(race => {
      const source = details.get(key(race));
      const reference = internalByKey.get(key(race));
      const captured = instant(race.captured_at);
      if (!source?.capture_id || source.capture_id !== (race.capture_id ?? reference?.capture_id)) return race;
      if (!race.capture_id && (!captured || captured.getTime() !== instant(reference?.captured_at)?.getTime())) return race;
      // An approved race keeps its public tickets (sorted pair); the scored line comes from the internal row
      // of the same capture, whose pair keeps the lead first.
      const pair = reference?.capture_id === source.capture_id ? reference?.analysis?.pair : null;
      return {...race, source_detail: source, ...(Array.isArray(pair) ? {scored_pair: pair} : {})};
    });
    result = {...result, races};
  }
  return result;
}

export async function readDaily(app, day, {getFirestore, doc, getDocFromServer},
                                {db, path = [collection], status = "approved_official_v1"} = {}) {
  try {
    const snapshot = await getDocFromServer(doc(db ?? getFirestore(app), ...path, day));
    if (!snapshot.exists()) return {state: "empty"};
    const data = snapshot.data();
    if (data?.schema_version !== "1" || data.publication_status !== status || data.race_date !== day || !Array.isArray(data.races)) {
      return {state: "missing"};
    }
    const seen = new Set();
    for (const race of data.races) {
      if (!race || typeof race.venue_code !== "string" || !/^\d{2}$/.test(race.venue_code) ||
          !Number.isInteger(race.race_number) || race.race_number < 1 || race.race_number > 12) {
        return {state: "missing"};
      }
      const key = race.venue_code + "/" + race.race_number;
      if (seen.has(key)) return {state: "missing"};
      seen.add(key);
    }
    return data.races.length ? {state: "ready", races: data.races, updatedAt: data.updated_at} : {state: "empty"};
  } catch (error) {
    if (error.code === "permission-denied" || error.code === "unauthenticated") return {state: "denied"};
    if (["unavailable", "deadline-exceeded"].includes(error.code) || error instanceof TypeError) {
      return {state: "network"};
    }
    return {state: "error"};
  }
}

export function officialScore(race) {
  const score = race.scoring;
  if (score?.status === "missing_data") return {state: "欠損"};
  // Admin-only internal rows: engine score with the policy rank, before approval.
  if (score?.status === "internal_scored" && Number.isFinite(score.score) && ranks.includes(score.rank)) {
    return {state: "内部採点（未承認）", score: score.score, rank: score.rank, scoredAt: score.scored_at};
  }
  if (score?.status !== "official_scored" || score.final_score_allowed !== true) {
    return {state: "未採点"};
  }
  if (!Number.isFinite(score.score) || !ranks.includes(score.rank) || !instant(score.scored_at)) {
    return {state: "欠損"};
  }
  return {state: "正式採点済み", score: score.score, rank: score.rank, scoredAt: score.scored_at};
}

export function sortedRaces(races, period) {
  return races.filter(race => !period || race.period === period).sort((left, right) =>
    (instant(left.scheduled_start_at)?.getTime() ?? Infinity) -
    (instant(right.scheduled_start_at)?.getTime() ?? Infinity) ||
    left.venue_code.localeCompare(right.venue_code) || left.race_number - right.race_number);
}
