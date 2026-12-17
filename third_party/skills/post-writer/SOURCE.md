# Source

- Repository: https://github.com/blotato/contentskills (skills/post-writer)
- Commit: 003a60a6f9135980ea519210d33c5bf113b76329 (2026-12-13)
- Licence: MIT, Copyright (c) 2026 Blotato (see LICENSE)
- Copied: 2026-12-17

## Changes made here
The original reads and saves the brand brief through the ContentSkills local server
(`contentskills_*` tools), which this project does not install. Every such call was replaced with
reading or writing `brand-brief.md` in the project root, and calls to fetch other skills with
`contentskills_get_skill` were replaced with the plain skill name. Hand-offs to Blotato scheduling
(`post-scheduler`) and to the ContentSkills video pipeline (`make-video`) were removed: nothing in
this project posts from a skill. The rest of the text is unchanged.

Also changed here (2026-12-17, after testing on this channel's Shorts): when brand-brief.md is missing it writes from the request instead of running the brand-brief skill, which this project does not install; and the grade loop stops after 3 re-grades, because the grader marks fiction down on polarity and share-worthiness, so a story caption may never reach 8 (CLAUDE.md: no blind retries).
