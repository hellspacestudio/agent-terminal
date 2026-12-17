---
name: in-this-town-story
description: Use when someone wants an "In this town" or "In this world" story for a vertical short (TikTok, YouTube Shorts, Instagram Reels). Tests the rule, lays the story out on the eleven measured beats with a twist kind, writes the narration at the form's pace (about 264 words a minute, sentences of about 7 words) and checks it with a script checker before handing it over.
---

# In this town story

An In this town (or In this world) short opens on one impossible rule, shows life under it, and follows one kid through the day
the rule turns on someone they love, until they use the rule against itself. This skill writes the narration for one, to the
beats measured on 30 transcripts and 15 full video reads, and checks it.

It writes the script only. It does not make the video, and it does not write a rule taken from an existing short: this genre is
crowded, so the person should search their rule before posting.

## Ask first

Use what the person already said. Ask only for what is missing, in one message:

1. The rule, or a theme to find one (family, school, money, time and clocks, weather, animals, food, jobs, holidays).
2. The length: about a minute (about 280 words) or two to three minutes (about 610 words).
3. The tone: funny, eerie or tender.
4. Who the kid loves: a little sister, a best friend, a parent or a grandparent.
5. A twist kind, if they have one in mind (see [twists.md](twists.md)); otherwise pick the one the rule's wording suits.

## 1. Test the rule

A rule is ready when all five are yes. If one is no, say which and offer a reworded rule.

1. Can it be said in one sentence that starts "In this town," and be understood by a child?
2. Can it be seen on a person or in the street, with no explanation?
3. Does it cost something, and does the cost have a number or a clock in it?
4. Does its exact wording leave one honest gap the hero can use at the end?
5. Does the first picture of life under it make you ask what happens when it goes wrong?

## 2. Lay out the beats

Fill the eleven beats in [beats.md](beats.md), in order. The trouble lands at about 35% of the words, the idea at about 64% and
the twist near 74%. Plant two to six small details (a habit, a saying, an object, one word of the rule) before the trouble, each
said once and plainly, and pay every one off by the end. Pick the twist kind now and plant the one detail it needs in the first
third.

## 3. Write it

- A kid who lives there tells it as "I". The rule in the present tense, the story in the past tense.
- Words a ten-year-old says. Sentences of about 7 words, one picture each. One sentence a line.
- The rule sentence is 8 to 12 words and starts "In this town,". It is heard within about 3 seconds.
- People are roles (the baker, my teacher), with one name at most. About three quoted lines, all read by the narrator.
- At the peak, count out loud ("three hundred, two fifty, two hundred"). Say sound words ("Click.", "Tick.").
- End on the new normal: a line starting "Now", then a last line of about 8 words that says the rule again with one thing
  changed. Stop there.

Never: a stranger with the answer, a dream, a power nobody mentioned, a moral, "and that's when I learned", an ask to follow, a
part two.

## 4. Check it

Run the checker on the script, with the length aimed at:

```bash
node check.mjs --seconds 60 script.txt
```

Fix every FAIL. Read each WARN and fix it unless the story has a reason (one of the examples ends on its game's line instead of a
"Now" line, on purpose). Run it again until it passes.

## 5. Hand it over

Give the narration, one sentence a line, with the beat names as headings, then the checker's summary line. If they want the
voice and the sound too: one young, bright, dry voice reads every line at about 264 words a minute, and the score follows the
story in six cues ([music.md](music.md)).

Two worked scripts are in the repository's examples folder: Don't look (about 82 seconds) and Good aim (about two minutes).

Related skills by the same authors: rules horror stories (viewgum/rules-horror-story-skill), stickman history videos
(viewgum/stickman-history-video-skill) and quiz shorts (viewgum/quiz-shorts-skill), all on GitHub.
