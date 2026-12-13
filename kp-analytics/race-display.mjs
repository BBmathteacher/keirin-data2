import {today} from "./daily.mjs";

export const modelNames = Object.freeze({
  challenge: "A級チャレンジ", a12_escape: "A級1・2班 逃げ", a12_makuri: "A級1・2班 捲り",
  a12_sashi: "A級1・2班 差し", s_escape: "S級 逃げ", s_makuri: "S級 捲り", s_sashi: "S級 差し",
});
export const modelName = key => Object.hasOwn(modelNames, key) ? modelNames[key] : key;

export function shiftDate(day, offset) {
  const date = new Date(day + "T00:00:00Z");
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || !Number.isFinite(+date) ||
      date.toISOString().slice(0,10) !== day) return null;
  date.setUTCDate(date.getUTCDate() + offset);
  return date.toISOString().slice(0,10);
}

export function raceState(start, result, now = Date.now()) {
  if (result === "final") return ["final", "結果確定"];
  if (result === "cancelled") return ["cancelled", "開催中止"];
  const date = typeof start?.toMillis === "function" ? start.toMillis() : Date.parse(start);
  if (!Number.isFinite(date)) return ["unknown", "発走時刻未確認"];
  return date > now ? ["upcoming", "発走前"] : ["waiting", "結果待ち"];
}

export function racePreferences(input) {
  return {
    tab: [0,1,2,3].includes(input?.tab) ? input.tab : 0,
    rank: ["all","SS","S","A","B"].includes(input?.rank) ? input.rank : "all",
    order: ["start","score","venue"].includes(input?.order) ? input.order : "start",
  };
}

export function validRaceDay(day) {
  return shiftDate(day, 0) === day && day >= "2000-01-01" && day <= today();
}
