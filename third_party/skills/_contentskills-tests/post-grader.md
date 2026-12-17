# post-grader test (2026-12-17)

## Exact input

Invoked with the Skill tool (`post-grader`), arguments:

> Grade each of these as a YouTube Shorts narration opener (Roblox dungeon horror story channel).
> (a) current, rejected short02: "In this dungeon, you never cry inside the safe room. If you do, you have five seconds before the crystal notices."
> (b) short02 v1: "If you count to 40 on these stairs, you have 10 seconds before something counts back."
> (c) short01 first two lines: "In this dungeon, if something below floor three calls your name, you have ten seconds to cover your ears. I'm Rowan. My little brother Finn and I practiced those ten seconds every single night, just in case."

Sources: (a) `videos\short02\story.json` line 1, (b) `videos\short02\versions\v1\story.json` line 1,
(c) `videos\short01\story.json` lines 1-2.

## Tool calls

The skill read `brand-brief.md` (root) for voice match. Nothing called a `contentskills_*` or Blotato
tool, and none was needed.

Assumed without asking: platform = YouTube Shorts (given); a narration opener is graded as the "post";
the brief's exception for spoken numbers ("ten seconds") counts as a pass on the digits rule.

## Summary

| Opener | post-grader | hookscore.py `--hook` |
|---|---|---|
| (a) short02 current, rejected | **5.9 / 10** | **59** WORKABLE (weakest: specificity) |
| (b) short02 v1 | **6.7 / 10** | **62** WORKABLE (weakest: curiosity) |
| (c) short01 lines 1-2 | **5.2 / 10** | not run (brief asked for a and b only) |

Both scorers rank v1 above the current version. post-grader separates them more (0.8 of 10 vs 3 of 100).

---

## (a) Post Grade: 5.9/10

| Dimension | Weight | Score | Note |
|---|---|---|---|
| Hook strength | 50% | 6/10 | First 3 words "In this dungeon" are the stock opener all 3 rejected Shorts share; the rule is fine but "the crystal notices" is vague. |
| Curiosity & specificity | 10% | 6/10 | "safe room" + "crying" is a good contradiction; "crystal" is unexplained, not intriguing. |
| Emotional charge | 10% | 6/10 | Forbidding crying hits a nerve, but no image of what happens. |
| Share-worthiness | 10% | 5/10 | Nothing a kid would repeat to a friend. |
| Voice match | 10% | 6/10 | Matches "calm kid", but it's the skeleton the brief flags as the reason for rejection. |
| Polarity | 5% | 4/10 | No arguable position (normal for fiction). |
| Platform fit | 5% | 7/10 | ~6 s spoken, fine for a Short. |

Voice rules: em dashes Pass · contractions Pass · numbers Pass (spoken-number exception in brief) ·
active voice Pass · filler words Pass · filler openers Pass · hashtags n/a.

Top 3 fixes
1. **Stock opener.** "In this dungeon, you never cry..." The same 3 words open every rejected Short, so a returning viewer scrolls. Fix: lead with the cost: "Cry in the safe room, and in five seconds the crystal eats your memories."
2. **Vague threat.** "before the crystal notices" names no consequence. Fix: state the cost in the same breath, as the 24x reference does ("...because every day somebody has to hurt the healer").
3. **Two sentences for one rule.** "If you do, you have five seconds" spends words on the condition. Fix: one sentence, rule + countdown + cost.

## (b) Post Grade: 6.7/10

| Dimension | Weight | Score | Note |
|---|---|---|---|
| Hook strength | 50% | 7/10 | "If you count to 40" is concrete and something the viewer can do; "something counts back" is eerie. Loses a point for opening on a conditional. |
| Curiosity & specificity | 10% | 7/10 | Digits, a place, an action. |
| Emotional charge | 10% | 6/10 | Creepy, not yet personal. |
| Share-worthiness | 10% | 6/10 | Kids will try counting stairs; that's a real share reason. |
| Voice match | 10% | 7/10 | Drops the flagged skeleton; no narrator intro. |
| Polarity | 5% | 4/10 | n/a for fiction. |
| Platform fit | 5% | 8/10 | ~5 s, tight. |

Voice rules: all Pass.

Top 3 fixes
1. **Countdown dilutes the threat.** "you have 10 seconds before" adds a second number that does nothing. Fix: "Count to 40 on these stairs, and something counts back."
2. **No stakes for the narrator yet.** Fix: line 2 should tie it to "my brother" in under 6 words (it nearly does).
3. **Conditional opener.** "If you" is softer than an imperative or a statement. Fix: start on the verb.

## (c) Post Grade: 5.2/10

| Dimension | Weight | Score | Note |
|---|---|---|---|
| Hook strength | 50% | 6/10 | Line 1 is decent ("calls your name", "cover your ears"); "something below floor three" is vague; stock opener. |
| Curiosity & specificity | 10% | 6/10 | Line 2 adds names but no new question. |
| Emotional charge | 10% | 5/10 | Line 2 is calm setup, dread drops. |
| Share-worthiness | 10% | 5/10 | |
| Voice match | 10% | 6/10 | Same skeleton ("I'm <name>. My brother..."). |
| Polarity | 5% | 4/10 | |
| Platform fit | 5% | 6/10 | ~11 s before anything happens; too slow for a Short's first seconds. |

Voice rules: filler words **Fail** ("just in case"), -0.5. Others Pass.

Top 3 fixes
1. **Line 2 is throat-clearing.** "I'm Rowan. My little brother Finn and I practiced..." spends ~5 s on setup. Fix: cut to "My brother Finn never covered his ears." (plants the twist).
2. **Stock opener.** As in (a).
3. **Filler.** "every single night, just in case" Fix: "every night".
