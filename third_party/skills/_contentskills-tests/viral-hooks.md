# viral-hooks test (2026-12-17), with storytelling-hooks for comparison

## Exact input

Read whole `videos\short02\story.json` (10 lines). Invoked with the Skill tool (`viral-hooks`), arguments:

> Platform: YouTube Shorts. Topic: the whole story of short02 "Never Cry in the Safe Room" (Roblox dungeon horror, kid narrator Cole): In this dungeon, you never cry inside the safe room; if you do, you have five seconds before the crystal notices. Cole and his brother Jace grew up two floors down; the safe room was the only warm place. Everyone there smiled all the time, even old Bram whose family went missing on floor six. Jace said they were brave; Cole thought they looked empty. Their dad didn't come back from floor four. Jace held it in three days, then cried in the safe room; the crystal hummed and every head turned. By morning Jace was smiling and asked who Dad was. Twist: the crystal doesn't punish crying, it eats the grief and the person goes with it. Cole never cries there and carries Dad for both. Last line: last night the crystal hummed while Cole slept, and this morning he can't remember why he's sad.

Then `storytelling-hooks` with the same story (asked for its 3 best hooks).

## Tool calls

viral-hooks read `brand-brief.md` (Strong Opinion / Wedge is TBD there, so no Contrarian wedge to use).
Nothing called a `contentskills_*` or Blotato tool. storytelling-hooks read its own `patterns.md`.

Assumed without asking: the "angle" is the twist (brother forgets dad); audience and goal from the brief's
guesses (kids 9-15, follows).

## viral-hooks output

**Best (Confession / Vulnerable, template #96 adapted):**
> My brother cried in the safe room once. The next morning, he didn't know our dad's name.

Alternates:
- Curiosity Gap (#35): "Nobody in our safe room ever cries. Here's what the crystal does to the ones who do."
- Contrarian (#10): "Everyone in the safe room smiles. That's how you know something's wrong."

First-3-words test: "My brother cried" pass · "Nobody in our" weak · "Everyone in the" weak.

Observation: the library is written for business posts. Receipt, Stolen Lessons, Listicle, Speed and
Urgency (about half of it) have no honest fill for a fiction story; the skill had to adapt templates. It
gives no visual or overlay layer.

## storytelling-hooks: 3 best (of 5 written)

1. **Spoken:** "My brother cried in the safe room for 5 seconds. By morning, he didn't know our dad's name."
   Levers: curiosity gap + emotional mirror + pattern/surprise. **First frame:** a tear on Jace's cheek,
   the crystal glowing behind him. **Overlay:** "DAY 4". *Recommended:* opens two gaps (what happened in
   5 seconds? what took his memory?) and the grief qualifies for story viewers.
2. **Spoken:** "Everyone in our safe room smiles. Even the man whose whole family vanished."
   Levers: pattern + surprise, curiosity gap. **First frame:** a row of grinning Roblox faces, one with
   empty eyes. **Overlay:** "NEVER CRY HERE".
3. **Spoken:** "There's a reason nobody in the safe room ever cries, and it isn't bravery."
   Levers: curiosity gap, conflict. **First frame:** the crystal humming, heads turning. **Overlay:**
   "the crystal is listening".

(Cut: "Jace held it in for 3 days. On day 4, the crystal heard him." and an "Ever held in tears..." line
that gave away too much.)

## Comparison

Both skills land on the same best hook (the brother forgetting dad). storytelling-hooks adds the first
frame and text overlay a Short needs and is built for stories; viral-hooks adds a fast first-3-words test
and labelled categories but is aimed at business posts. viral-hooks mostly duplicates storytelling-hooks
for this channel.
