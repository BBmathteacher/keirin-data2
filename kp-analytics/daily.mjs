// Read the public daily projection. Research archives are a separate contract.
const collection = "kr_analytics_daily_v1";
const ranks = ["SS", "S", "A", "B", "ランク外"];
const labels = {loading: "開催データを取得中", empty: "本日のデータ未登録",
  missing: "開催データ欠損", network: "通信エラー", denied: "開催データの読み取り権限がありません",
  error: "開催データの読み取りエラー"};
const zone = "Asia/Tokyo";
const dateFormat = new Intl.DateTimeFormat("sv-SE", {timeZone: zone, dateStyle: "short"});
const timeFormat = new Intl.DateTimeFormat("ja-JP", {
  timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const escape = value => String(value).replace(/[&<>"']/g, ch =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[ch]);
const text = value => typeof value === "string" && value.trim() ? escape(value) : "欠損";

function instant(value) {
  const date = typeof value?.toDate === "function" ? value.toDate() :
    typeof value === "string" && /T.*(?:Z|[+-]\d{2}:\d{2})$/.test(value) ? new Date(value) : null;
  return date instanceof Date && Number.isFinite(date.getTime()) ? date : null;
}

function time(value) {
  const date = instant(value);
  return date ? timeFormat.format(date) + " JST" : "欠損";
}

export function today(now = new Date()) {
  return dateFormat.format(now);
}

export async function readDaily(app, day, {getFirestore, doc, getDocFromServer}) {
  try {
    const snapshot = await getDocFromServer(doc(getFirestore(app), collection, day));
    if (!snapshot.exists()) return {state: "empty"};
    const data = snapshot.data();
    if (data?.schema_version !== "1" || data.publication_status !== "approved_official_v1" || data.race_date !== day || !Array.isArray(data.races)) {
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
    return data.races.length ? {state: "ready", races: data.races} : {state: "empty"};
  } catch (error) {
    if (error.code === "permission-denied" || error.code === "unauthenticated") return {state: "denied"};
    if (["unavailable", "deadline-exceeded"].includes(error.code) || error instanceof TypeError) {
      return {state: "network"};
    }
    return {state: "error"};
  }
}

function publication(race) {
  const score = race.scoring;
  if (score?.status === "missing_data") return ["欠損", "—", "—", "—"];
  if (score?.status !== "official_scored" || score.final_score_allowed !== true) {
    return ["未採点", "—", "—", "—"];
  }
  if (!Number.isFinite(score.score) || !ranks.includes(score.rank) || !instant(score.scored_at)) {
    return ["欠損", "—", "—", "欠損"];
  }
  const rank = score.rank;
  const stamp = rank === "ランク外" ? "—" :
    '<img class="race-stamp" src="assets/rank-' + rank.toLowerCase() + '.png" alt="' + rank + ' 評価スタンプ">';
  return [escape(score.score), rank, stamp, time(score.scored_at)];
}

export function dailyTable(data, period) {
  if (data.state !== "ready") return '<div class="empty" role="status">' + labels[data.state] + "</div>";
  const races = data.races.filter(race => !period || race.period === period).sort((left, right) =>
    (instant(left.scheduled_start_at)?.getTime() ?? Infinity) -
    (instant(right.scheduled_start_at)?.getTime() ?? Infinity) ||
    left.venue_code.localeCompare(right.venue_code) || left.race_number - right.race_number);
  if (!races.length) return '<div class="empty" role="status">該当する時間帯の登録データなし</div>';
  const headers = ["開催場", "R", "発走予定", "級班", "点数・状態", "ランク", "評価", "データ取得日時", "採点日時"];
  const body = races.map(race => {
    const [score, rank, stamp, scoredAt] = publication(race);
    return "<tr>" + [text(race.venue_name), race.race_number, time(race.scheduled_start_at), text(race.grade),
      score, rank, stamp, time(race.captured_at), scoredAt].map(cell => "<td>" + cell + "</td>").join("") + "</tr>";
  }).join("");
  return '<div class="tablewrap"><table><thead><tr>' + headers.map(label => '<th scope="col">' + label + "</th>").join("") +
    "</tr></thead><tbody>" + body + "</tbody></table></div>";
}
