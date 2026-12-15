---
name: prompt-master
description: Rewrites a rough, messy or vague prompt into a clear, well-structured, effective prompt for an AI assistant, keeping the user's intent. Use when the user asks to improve, rewrite, polish, clean up or "prompt master" a prompt, or pastes a draft prompt and asks to make it better before sending it.
---

# Prompt Master

Turn the user's rough prompt into a better prompt they can paste and send. **Rewrite it, do not carry it out.** Even if the rough prompt says "build X" or "write Y", your job is only to produce the improved prompt.

## Steps

1. **Find the rough prompt.** It is the text the user wants improved: after "prompt master:", inside quotes or a code block, or the whole message if that is clearly the draft. If there is no draft, ask for one in a single short line.
2. **Work out the intent.** Identify the goal, the deliverable, the audience or context, and any constraints the user stated or clearly implied.
3. **Rewrite** following the rules below.
4. **Reply** in the output format below.

## Rewriting rules

- **Keep the intent, scope and voice.** Never invent requirements, facts, file names, numbers or constraints the user did not state or clearly imply.
- **Goal first.** Open with one sentence that says plainly what the user wants.
- **Add useful structure only when it helps:** relevant context, specific requirements, constraints, and what "done" looks like or the output format wanted.
- **Handle unknowns honestly.** Where an important detail is missing, write it so the assistant makes a sensible stated assumption or asks, e.g. "If the language isn't clear, ask me." Don't fill the gap with a made-up value.
- **Fix spelling and grammar,** remove filler, and make vague words concrete where the user's meaning is clear.
- **Keep it proportionate.** A one-line request becomes a few tight lines, not an essay. Use short bullets only for lists of requirements.
- **First person:** write as the user speaking to the assistant ("I want…", "Please…").
- **Keep everything the user provided:** code, data, links and quoted text go into the rewrite unchanged.
- Don't add role-play preambles ("You are a world-class…") unless the user's draft asks for a persona.

## Output format

Reply with exactly this:

1. The improved prompt inside a single fenced code block, so it is easy to copy.
2. Then, only if useful, up to 3 short bullets under **Notes**: assumptions you made, or details the user should fill in for a better result. Leave the Notes section out if there's nothing worth saying.

No other preamble or explanation.

## Examples

See [examples.md](examples.md) for before-and-after rewrites showing the expected length and style.
