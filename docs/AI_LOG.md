# AI Log

## Tools I used

- Claude (Opus 5.6): comparing the tracks, analysing the seed data, writing the code and tests, and drafting these documents.
- [ADD ANY OTHER AI TOOL YOU USED, AND WHAT FOR, OR DELETE THIS LINE]

## Three prompts that mattered

1. **Choosing a track.** I gave Claude the challenge repo. It analysed the messy file before recommending anything and found that IDs are shared by different addresses. I picked Track 3.
2. **The merge policy.** Asked when two records should merge, I wrote the policy myself: four conditions, when to send a pair to review, and which source wins per field. That became `cleaner/rules.py` and `cleaner/match.py`.
3. **"Let's create this."** Claude built the app from that policy, then tested it on Postgres, on generated files and in a real browser.

## Where the AI was wrong

- **Dates.** Claude first said 39 dates had no safe automatic fix. A closer check showed that the file proves its own formats, because dates like 27-12-2026 can only be day-first. The importer now learns the format from each file.
- **Missing history.** In the first version, a reviewer who kept the old price left no record of that choice, and the house was credited to the wrong source. All 68 tests passed at that point. It was caught by looking at the finished page. A new test covers it.
- **Misleading trend.** The first version called a source "45 points better" based on 2 rows. It now needs at least 10.
- **Wrong credit, twice.** The import report said a person had rejected a row that the rules had left out. Later, saving a price decision credited the house to the wrong source. The tests passed both times. Both showed up while using the live site, and both now have tests.

## How I verified the work

- 72 automated tests. GitHub runs them on SQLite and Postgres after every change.
- Published values are compared with the challenge's clean reference file.
- 50 generated files (7,006 rows) with known answers: 0 wrong merges, 0.4% of true pairs missed.
- 60 deliberately broken files (3,916 requests): no crashes, and no duplicate houses or missing prices in the export.
- I used the live site myself: imported both files, settled a price conflict and merged a misspelled address.
- [ADD THE HOUSES YOU CHECKED BY HAND, AND WHAT YOU FOUND]

## What I did without AI

- The merge conditions, the review rules, the source rankings and the choice of stack.
- [ADD WHAT YOU WOULD NOT TRUST AI TO DO ON A TEAM, AND WHY]

## Full history

[ADD CHAT LINK, PLUS A LINK FOR ANY OTHER AI TOOL]
