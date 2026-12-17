#!/usr/bin/env node
// Checks a rules horror script for a vertical short: the setting and its rules up front, three to five numbered rules, none
// explained, a length at the form's pace, and an ending on one new rule. Node 18 or newer, no dependencies.
// Usage: node check.mjs [--seconds 60] [--json] script.txt   (or pipe the script in)
// Exit 0: no FAIL (WARN lines are advice). Exit 1: at least one FAIL. Exit 2: bad usage or no script.
import { readFileSync, realpathSync } from "node:fs";
import { fileURLToPath } from "node:url";

export const WPM = 143; // the median read of the 71 narrations measured
export const WORDS_PER_SECOND = WPM / 60;

const NUMBER_WORDS = "one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth";
const RULE_LINE = new RegExp(`^\\s*(?:rule\\s+(?:\\d{1,2}|${NUMBER_WORDS})\\s*[.:)-]|(?:rule\\s+)?\\d{1,2}\\s*[.):])\\s*`, "i");
const NEW_RULE = /^\s*(?:new rule\b|never\b|do not\b|don'?t\b|always\b|if\b|when\b|after\b|before\b|at \d)/i;
const SPECIFIC = new RegExp(`\\d|\\b(?:${NUMBER_WORDS}|midnight|noon|dawn|dusk|o'?clock|twice|once|red|blue|green|yellow|white|black|gray|grey|orange|purple)\\b`, "i");
const EXPLAINS = /\b(?:because|so that|otherwise|or else|in order to|that'?s why|or (?:it|they|he|she|you) will)\b/i;
const GORE = /\b(?:blood|bloody|bleeding|gore|gory|guts|corpse|dismember\w*|stab\w*|sever(?:ed)?|decapitat\w*|mutilat\w*|entrails|torture\w*)\b/i;

const NEVER = [
  [/\bpart (?:two|2)\b|\bto be continued\b/i, "asks for a part two"],
  [/\bthe moral\b|\blesson (?:is|was) that\b|\band that'?s when I learned\b/i, "says a moral out loud"],
  [/\bfollow (?:for|me|us)\b|\bsubscribe\b|\blike and (?:share|subscribe)\b|\bhit the like\b/i, "asks the viewer to follow or like"],
];

/** The script's lines, then its sentences: a numbered rule stays one line; other lines split after . ! or ?. */
export function lines(text) {
  return text
    .split(/\n+/)
    .map((line) => line.trim())
    .filter((line) => /\p{L}/u.test(line));
}

export function sentences(text) {
  return lines(text)
    .flatMap((line) => (RULE_LINE.test(line) ? [line] : line.split(/(?<=[.!?]["”’]?)\s+(?=["“A-Z0-9])/)))
    .map((s) => s.trim())
    .filter((s) => /\p{L}/u.test(s));
}

export const wordCount = (text) => (text.match(/[\p{L}\p{N}][\p{L}\p{N}'’:-]*/gu) ?? []).length;

/** Every check, in order: { level: "PASS" | "WARN" | "FAIL", check, detail }. `seconds`: the length aimed at, if any. */
export function checkScript(text, { seconds } = {}) {
  const list = sentences(text);
  const words = list.reduce((sum, s) => sum + wordCount(s), 0);
  const out = [];
  const add = (level, check, detail) => out.push({ level, check, detail });

  // Where each sentence starts, as a share of the words (0 to 100).
  let before = 0;
  const at = list.map((s) => {
    const share = Math.round((100 * before) / Math.max(words, 1));
    before += wordCount(s);
    return share;
  });
  const ruleIdx = list.map((s, i) => (RULE_LINE.test(s) ? i : -1)).filter((i) => i >= 0);
  const lastIdx = list.length - 1;
  const endsOnRule = lastIdx >= 0 && (RULE_LINE.test(list[lastIdx]) || NEW_RULE.test(list[lastIdx]));
  // The rules handed out are the numbered lines; a numbered last line set apart from them by the story is the new rule.
  const newRuleAt = ruleIdx.includes(lastIdx) && lastIdx > 0 && !RULE_LINE.test(list[lastIdx - 1]) ? lastIdx : -1;
  const handed = ruleIdx.filter((i) => i !== newRuleAt).map((i) => list[i]);

  const opening = list.slice(0, 2).join(" ");
  add(/\brules?\b|\blist\b|\bnote\b|\bsign\b|\bcard\b/i.test(opening) ? "PASS" : "WARN", "setting and warning", /\brules?\b|\blist\b|\bnote\b|\bsign\b|\bcard\b/i.test(opening) ? `"${list[0]}"` : "the first two sentences should place us and say someone left rules (\"My first night at the ferry office, the manager left me four rules.\")");

  if (!handed.length) add("FAIL", "numbered rules", "no numbered rules found: write each rule on its own line, starting \"1.\" or \"Rule one:\"");
  else {
    const n = handed.length;
    add(n >= 3 && n <= 5 ? "PASS" : "WARN", "numbered rules", `${n} rule${n === 1 ? "" : "s"} handed out (a short holds three to five; a minute about four)`);
    const firstRule = at[ruleIdx[0]];
    add(firstRule <= 25 ? "PASS" : "WARN", "rules early", `the first rule starts at ${firstRule}% of the words (the one-minute template reads them from about 5 to 30 seconds)`);
    const specific = handed.filter((r) => SPECIFIC.test(r.replace(RULE_LINE, ""))).length;
    add(specific ? "PASS" : "WARN", "specific rules", `${specific} of ${n} name a time, a number or a color; every rule should name a time, a number, an object or a place`);
    const explained = handed.filter((r) => EXPLAINS.test(r.replace(RULE_LINE, "")));
    add(explained.length ? "WARN" : "PASS", "unexplained rules", explained.length ? `${explained.length} rule${explained.length === 1 ? "" : "s"} give a reason; cut it, the viewer supplies the reason: ${explained.map((r) => `"${r.slice(0, 70)}"`).join(" ")}` : "no rule says why it exists");
  }

  const est = words / WORDS_PER_SECOND;
  add("PASS", "length", `${words} words, about ${Math.round(est)} seconds at ${WPM} words a minute`);
  if (seconds) {
    const target = Math.round(seconds * WORDS_PER_SECOND);
    const off = Math.abs(words - target) / target;
    add(off <= 0.15 ? "PASS" : "WARN", "length vs target", `aimed at ${seconds} s, about ${target} words; this is ${Math.round(off * 100)}% ${words > target ? "over" : "under"}`);
  }

  add(/\bI\b/.test(text) ? "PASS" : "WARN", "first person", /\bI\b/.test(text) ? "told as \"I\"" : "no \"I\": 45 of the 67 measured narrations with captions are told in the first person");

  const last = list[lastIdx] ?? "";
  add(endsOnRule ? "PASS" : "WARN", "new rule last", endsOnRule ? `"${last}"` : "end on what the broken rule protected, then one new rule as the last line");

  const gore = list.filter((s) => GORE.test(s));
  add(gore.length ? "WARN" : "PASS", "implied, not shown", gore.length ? `${gore.length} line${gore.length === 1 ? "" : "s"} show harm; keep the danger implied (YouTube age-restricts content not suitable for all audiences): ${gore.map((s) => `"${s.slice(0, 60)}"`).join(" ")}` : "no gore words");

  for (const [pattern, what] of NEVER) {
    const hit = list.find((s) => pattern.test(s));
    if (hit) add("FAIL", "never", `${what}: "${hit.slice(0, 80)}"`);
  }
  return { words, seconds: Math.round(est), rules: handed.length, sentences: list.length, results: out };
}

function main(argv) {
  const args = argv.slice(2);
  const json = args.includes("--json");
  const at = args.indexOf("--seconds");
  const seconds = at >= 0 ? Number(args[at + 1]) : undefined;
  if (at >= 0 && !(seconds > 0)) {
    console.error("--seconds needs a number, such as 60");
    return 2;
  }
  const file = args.filter((a, i) => !a.startsWith("--") && i !== at + 1)[0];
  let text;
  try {
    text = readFileSync(file ?? 0, "utf8");
  } catch {
    console.error("usage: node check.mjs [--seconds 60] [--json] script.txt (or pipe the script in)");
    return 2;
  }
  if (!text.trim()) {
    console.error("no script given");
    return 2;
  }
  const report = checkScript(text, { seconds });
  if (json) console.log(JSON.stringify(report, null, 2));
  else {
    for (const r of report.results) console.log(`${r.level.padEnd(4)}  ${r.check}: ${r.detail}`);
    const fails = report.results.filter((r) => r.level === "FAIL").length;
    const warns = report.results.filter((r) => r.level === "WARN").length;
    console.log(`\n${fails} FAIL, ${warns} WARN`);
  }
  return report.results.some((r) => r.level === "FAIL") ? 1 : 0;
}

const isMain = (() => {
  try {
    return realpathSync(process.argv[1]) === realpathSync(fileURLToPath(import.meta.url));
  } catch {
    return false;
  }
})();
if (isMain) process.exitCode = main(process.argv);
