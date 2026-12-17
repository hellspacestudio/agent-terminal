#!/usr/bin/env node
// Checks an "In this town" script against the form's measured pace and shape. Node 18 or newer, no dependencies.
// Usage: node check.mjs [--seconds 60] [--json] script.txt   (or pipe the script in)
// Exit 0: no FAIL (WARN lines are advice). Exit 1: at least one FAIL. Exit 2: bad usage or no script.
import { readFileSync } from "node:fs";

export const WPM = 264; // the median read of the 30 transcripts measured
export const WORDS_PER_SECOND = WPM / 60; // 4.4

const BANNED = [
  [/\b(?:it was|it had all been) (?:all )?(?:just )?a dream\b|\bthen I woke up\b/i, "ends in a dream"],
  [/\band that'?s when I learned\b|\bthe moral\b|\blesson (?:is|was) that\b/i, "says a lesson out loud"],
  [/\bpart (?:two|2)\b|\bto be continued\b/i, "asks for a part two"],
  [/\bfollow (?:for|me|us)\b|\bsubscribe\b|\blike and (?:share|subscribe)\b|\bhit the like\b/i, "asks the viewer to follow or like"],
];

/** The script's sentences: one per line, and lines split again after . ! or ? (a quote's closing mark kept with it). */
export function sentences(text) {
  return text
    .split(/\n+/)
    .flatMap((line) => line.split(/(?<=[.!?]["”’]?)\s+(?=["“A-Z0-9])/))
    .map((s) => s.trim())
    .filter((s) => /\p{L}/u.test(s));
}

export const wordCount = (text) => (text.match(/[\p{L}\p{N}][\p{L}\p{N}'’-]*/gu) ?? []).length;

const median = (values) => {
  if (!values.length) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
};

/** Where a matching sentence starts, as a share of the script's words (0 to 100), or null. */
function placeOf(list, test) {
  let before = 0;
  const total = list.reduce((sum, s) => sum + wordCount(s), 0);
  for (const s of list) {
    if (test.test(s)) return Math.round((100 * before) / Math.max(total, 1));
    before += wordCount(s);
  }
  return null;
}

/** Every check, in order: { level: "PASS" | "WARN" | "FAIL", check, detail }. `seconds`: the length aimed at, if any. */
export function checkScript(text, { seconds } = {}) {
  const list = sentences(text);
  const words = list.reduce((sum, s) => sum + wordCount(s), 0);
  const lengths = list.map(wordCount);
  const out = [];
  const add = (level, check, detail) => out.push({ level, check, detail });

  const first = list[0] ?? "";
  if (/^(?:In this (?:town|world)),/i.test(first)) add("PASS", "rule first", `"${first}"`);
  else add("FAIL", "rule first", `the first sentence should state the rule and start "In this town," (got "${first.slice(0, 80)}")`);
  const ruleWords = wordCount(first);
  add(ruleWords >= 8 && ruleWords <= 12 ? "PASS" : "WARN", "rule length", `${ruleWords} words (the measured rule sentence: 8 to 12, a median of 12)`);

  const est = words / WORDS_PER_SECOND;
  add("PASS", "length", `${words} words, about ${Math.round(est)} seconds at ${WPM} words a minute`);
  if (seconds) {
    const target = Math.round(seconds * WORDS_PER_SECOND);
    const off = Math.abs(words - target) / target;
    add(off <= 0.15 ? "PASS" : "WARN", "length vs target", `aimed at ${seconds} s, about ${target} words; this is ${Math.round(off * 100)}% ${words > target ? "over" : "under"}`);
  }

  const med = median(lengths);
  add(med <= 9 ? "PASS" : "WARN", "sentence length", `median ${med} words a sentence over ${list.length} sentences (the measured median: 7)`);
  const long = list.filter((s) => wordCount(s) > 16);
  add(long.length ? "WARN" : "PASS", "long sentences", long.length ? `${long.length} over 16 words; split them into one picture each: ${long.map((s) => `"${s.slice(0, 60)}..."`).join(" ")}` : "none over 16 words");

  add(/\bI\b/.test(text) ? "PASS" : "WARN", "first person", /\bI\b/.test(text) ? "told as \"I\"" : "no \"I\": 27 of the 30 measured scripts are told by a kid as \"I\"");

  const trouble = placeOf(list, /^(?:Until|Then (?:one|came)|One (?:day|morning|afternoon|night|evening)|But one)\b/i);
  add(trouble === null ? "WARN" : trouble >= 20 && trouble <= 45 ? "PASS" : "WARN", "the trouble", trouble === null ? "no line like \"Until one afternoon\" or \"Then one Saturday\"; the trouble lands at about 35%" : `at ${trouble}% of the words (measured: about 35%)`);
  const idea = placeOf(list, /\b(?:that'?s when I realized|then I realized|and I thought|I looked down|I knew)\b/i);
  add(idea === null ? "WARN" : idea >= 50 && idea <= 75 ? "PASS" : "WARN", "the idea", idea === null ? "no line like \"That's when I realized\"; the idea lands at about 64%" : `at ${idea}% of the words (measured: about 64%)`);

  const last = list.at(-1) ?? "";
  add(wordCount(last) <= 12 ? "PASS" : "WARN", "last line", `${wordCount(last)} words: "${last}" (the measured last line: about 8 words, the rule again with one thing changed)`);
  const nowLine = placeOf(list, /^Now\b/);
  add(nowLine !== null && nowLine >= 80 ? "PASS" : "WARN", "new normal", nowLine !== null && nowLine >= 80 ? `a line starting "Now" at ${nowLine}%` : "no line starting \"Now\" near the end; most scripts close on the new normal");

  const quotes = (text.match(/["“][^"”]+["”]/g) ?? []).length;
  add(quotes <= 6 ? "PASS" : "WARN", "quoted lines", `${quotes} quoted (the measured median: 3, all read by the narrator)`);

  for (const [pattern, what] of BANNED) {
    const hit = list.find((s) => pattern.test(s));
    if (hit) add("FAIL", "never", `${what}: "${hit.slice(0, 80)}"`);
  }
  return { words, seconds: Math.round(est), sentences: list.length, results: out };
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

if (import.meta.url === `file://${process.argv[1]}`) process.exitCode = main(process.argv);
