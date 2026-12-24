# AI Log

> DRAFT for Simran: this lists what happened in our Claude chat. Correct anything that's off, add other tools you used, fill in the TODOs, then delete this note.

## Tools I used

- Claude (Opus 5.6): comparing the tracks, analysing the seed data, writing the code and tests, and drafting these documents.
- TODO: any other tool.

## Three prompts that mattered

1. **Choosing a track.** I gave Claude the challenge repo. It analysed the messy file before recommending anything and found that IDs are shared by different addresses. I picked Track 3.
2. **The merge policy.** Asked when two records should merge, I wrote the policy myself: four conditions, when to send a pair to review, and which source wins per field. That became `cleaner/rules.py` and `cleaner/match.py`.
3. **"Let's create this."** Claude built the app from that policy, then tested it on Postgres, on generated files and in a real browser.

## Where the AI was wrong

- **Dates.** Claude first said 39 dates had no safe automatic fix. A closer check showed that the file proves its own formats, because dates like 27-12-2026 can only be day-first. The importer now learns the format from each file.
- **Missing history.** In the first version, a reviewer who kept the old price left no record of that choice, and the house was credited to the wrong source. All 68 tests passed at that point. It was caught by looking at the finished page. A new test covers it.
- **Misleading trend.** The first version called a source "45 points better" based on 2 rows.

## How I verified the work

- 70 automated tests, run on SQLite, on Postgres and on a fresh install.
- Published values are compared with the challenge's clean reference file.
- 50 generated files (7,006 rows) with known answers: 0 wrong merges, 0.4% of true pairs missed.
- TODO: what you checked yourself. For example, pick three houses, compare the raw rows with the result by hand, and name them here.

## What I did without AI

- The merge conditions, the review rules, the source rankings and the choice of stack.
- TODO: anything else, and what you would not trust AI to do on a team.

## Full history

TODO: share link to the Claude chat, plus any other tool.
