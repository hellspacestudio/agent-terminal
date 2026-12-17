---
name: rules-horror-story
description: Use when someone wants a rules horror story (a horror story told through a list of rules, at a night shift, a house or a camp) for a vertical short on TikTok, YouTube Shorts or Instagram Reels. Picks a setting with someone who hands out the rules, writes three to five specific, unexplained rules, plants the problem, has the narrator break one rule for a kind reason, ends on what it protected and one new rule, and checks the script with a checker.
---

# Rules horror story

Rules horror tells a horror story through a list of rules. A new job, a house or a camp hands someone the rules they must follow,
and the rules themselves say what is out there: "At 2:10, the radio will say your name. Do not answer." Nothing has to be shown;
the viewer fills in why each rule exists. The turn comes when a rule is broken, two rules contradict each other, or a rule turns out
to be a lie.

The form grew up long. Of 71 rules horror narrations found by YouTube search on November 26, 2026, the median ran about 22 minutes
with a median of 6 numbered rules, read at a median of 143 words a minute, and only 10 ran three minutes or less. A short has room
for far fewer rules: a minute holds about four. This skill writes the short version and checks it.

It writes the script only. It keeps the danger implied (no gore, no blood, no violence shown), and it does not copy a known story:
the form is crowded, so the person should search their setting and rules before posting.

## Ask first

Use what the person already said. Ask only for what is missing, in one message:

1. The setting, or a kind of place: a night shift job, a babysitting job, a rented house, a camp, a school.
2. The length: about a minute (about 150 words) is the template; a YouTube Short can run up to three minutes.
3. Who or what the narrator might break a rule for: a coworker, a child, a stranger, an animal.
4. The problem, if they have one in mind: two rules that cannot both be kept, a rule crossed out, or a rule that is missing.

## 1. Pick the setting and its keeper

One place, and someone who hands out the rules: a manager on the first night, a list on the fridge, a laminated card at the gate.
Jobs done alone at night lead what people search for (night shift rules, creepy job rules), with houses, schools and camps close
behind. A quiet place at night with one keeper is the strongest start.

## 2. Write the rules

Three to five, numbered, each one sentence:

- **Specific.** A time, a number, an object or a place: "After 1:00, do not refill the coffee in the blue pot."
- **Never explained.** No "because", no "or else". The viewer supplies the reason, and that is the fear.
- **Breakable.** Something a person could break by accident, or would break to be kind.
- **One quiet clash.** Let one rule contradict another, or leave one rule missing, so the narrator has to choose.

Test the idea before writing the script. It is ready when all five are yes; if one is no, say which and offer a fix.

1. Can each rule be said in one sentence with a time, a number or an object in it?
2. Does each rule imply a danger without naming it?
3. Would a kind or tired person break one of them?
4. Does breaking it reveal what the rule was really for?
5. Can the whole story be told in a minute with four rules?

## 3. Lay out the beats

Use the one-minute template in [template.md](template.md): the setting and the warning, the rules one a line, the problem, the rule
broken, the turn and the last line.

## 4. Write it

- Tell it in the first person, as the one handed the rules (45 of the 67 measured narrations with captions to read were).
- Read each rule as written, flat, like a notice. The narrator's own lines carry the feeling.
- After each rule, or a few of them, one short glimpse that the rule is real.
- The narrator breaks one rule once, for a reason a viewer would share, such as helping someone.
- End on what that rule was protecting, then one new rule as the last line, said or written. Cut there.
- Keep the danger implied, not shown. YouTube age-restricts content that is not suitable for all audiences, which hides it from
  anyone under 18 and from signed-out viewers.

Never: a "part 2", a moral said out loud, an ask to follow.

## 5. Check it

Run the checker on the script, with the length aimed at:

```bash
node check.mjs --seconds 60 script.txt
```

Write each rule on its own line starting "1.", "2." and so on, or "Rule one:". Fix every FAIL. Read each WARN and fix it unless the
story has a reason. Run it again until it passes.

## 6. Hand it over

Give the narration with the beat names as headings, then the numbered rules again as the on-screen text (each rule shows as it is
read, numbered, so the viewer can check them when the problem arrives; the last new rule can stay on screen to the final frame),
then the checker's summary line.

If they want the voice and the sound too: a calm, steady read at about 143 words a minute, far slower than the 264 of In this town
shorts. The music of rules horror videos was not measured; a quiet, held score with no beat leaves room for each rule.

Remind them to search their setting and rules before posting: a list too close to a known story reads as a copy, and YouTube's
monetization rules turn away content that is repetitive or mass-produced.

Two worked scripts are in the repository's examples folder: Unit 41 (about a minute) and The last chair (about 75 seconds).
