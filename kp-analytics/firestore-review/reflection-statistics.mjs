import {readFileSync} from "node:fs";
import {collectStatistics, summarize} from "../statistics.mjs";

const {day, pre, before, after, policy} = JSON.parse(readFileSync(0, "utf8"));
const tally = rows => summarize(collectStatistics(day, pre, rows, true), [day], "week", {}, policy);
console.log(JSON.stringify({before: tally(before), after: tally(after)}));
