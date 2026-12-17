# Rules for every agent working in this project

## No blind retries

Repeating the same action over and over when it isn't working is the definition of insanity.

- If an approach fails or keeps giving the same unsatisfactory result, do not retry it unchanged.
  Work out why it failed, then try a meaningfully different approach.
- When you delegate to or coordinate other agents, pass this rule on explicitly and check that
  they apply it.
- Keep evolving: learn from failures and successes and refine your methods as you go.

## Cost

Keep everything free: local tools (Blender, the built-in Windows voices) and free plans. Do not
spend paid credits without the owner's explicit yes.

## Debug before you fix

When a job, script or render fails, follow `.claude/skills/systematic-debugging/SKILL.md`
(from obra/superpowers, MIT): find the root cause before changing anything, test one hypothesis
at a time, and after three failed fixes stop and question the approach. This is how the
"No blind retries" rule above is carried out.
