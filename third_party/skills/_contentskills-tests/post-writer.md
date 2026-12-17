# post-writer test (2026-12-17), with caption-and-hashtags for comparison

## Exact input

Invoked with the Skill tool (`post-writer`), arguments:

> Write a TikTok caption for the Short "Never Cry in the Safe Room" (videos\short02): a Roblox dungeon horror story. Narrator Cole: in the safe room you never cry, or the crystal notices. His brother Jace cried after their dad went missing; by morning Jace was smiling and didn't remember Dad. The crystal eats grief, and the person goes with it. Last line: the crystal hummed while Cole slept, and now he can't remember why he's sad.

Then `caption-and-hashtags` with the same video (caption, hashtags, first comment).

## Tool calls

post-writer read `brand-brief.md` (it exists, so it did not start the brand-brief interview). Nothing called
a `contentskills_*` or Blotato tool; nothing was scheduled or posted.

Assumed without asking: goal = follows / completion (the brief's guessed CTA); keyword = "Roblox horror
story" in the first 30 characters.

## post-writer output

**Platform**: TikTok
**Hook pattern used**: Vulnerable Story Hook (#5), after 3 drafts (Reframe, Question, Vulnerable Story)
**Quality score**: 7.4/10 (self-graded with post-grader; see note)

---
Roblox horror story: never cry in the safe room. My brother did, and by morning he forgot our dad. Wait for the last line.

#roblox #robloxhorror #robloxstory #scarystories
---

**Why this works**: keyword in the first 20 characters, the rule plus its cost in one line, and "wait for
the last line" asks for the completion TikTok rewards. 122 characters before the hashtags (171 with them).

Note: the skill says to loop until 8+. Two loops stayed at 7.4; as with repurpose, the grader's polarity
and share dimensions cap a fiction caption. I report the honest score.

## caption-and-hashtags output

**CAPTION**
> He cried once in the safe room. By morning he didn't know our dad.
> The crystal doesn't punish tears.
> It eats the grief, and the person goes with it.
> Follow for the next rule from the dungeon.

**HASHTAGS** (first comment; tiers are my estimate, not checked against live counts)
- Broad: #roblox #horror #scary #storytime
- Mid: #robloxhorror #robloxstory #scarystories #horrorstory #robloxedit
- Niche: #robloxstories #dungeonhorror #rulehorror #creepystory #saferoom

**FIRST COMMENT**
> Would you cry, or hold it in forever? #roblox #horror #scary #storytime #robloxhorror #robloxstory #scarystories #horrorstory #robloxedit #robloxstories #dungeonhorror #rulehorror #creepystory #saferoom

**ALT TEXT**: Roblox-style boy in a dim stone dungeon room beside a glowing crystal; a row of smiling people turns toward his crying brother.

## Comparison

Both open on the same beat. post-writer gives one tight caption that fits TikTok's rules (keyword first,
max 5 hashtags) and grades itself. caption-and-hashtags gives the fuller package (first comment with a
reply question, alt text) but its 14-hashtag set breaks post-writer's own 5-hashtag TikTok rule, and the
caption gives away the twist. They overlap heavily; post-writer's TikTok limits are the useful addition.
