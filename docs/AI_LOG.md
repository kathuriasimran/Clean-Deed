# AI Log

## Tools I used

- Claude (Opus 5.6): comparing the tracks, analysing the seed data, writing the code and tests, and drafting these documents.
- [ADD ANY OTHER AI TOOL YOU USED, AND WHAT FOR, OR DELETE THIS LINE]

## Three prompts that mattered

1. **Choosing a track.** I gave Claude the challenge repo. It analysed the messy file before recommending anything and found that IDs are shared by different addresses. I picked Track 3.
2. **The merge policy.** Asked when two records should merge, I wrote the policy myself: four conditions, when to send a pair to review, and which source wins per field. That became `cleaner/rules.py` and `cleaner/match.py`.
3. **"Let's go through the rules one by one."** I questioned each rule with real listings in mind. That led to the high-price and house-size checks, the missing street type rule, the ZIP check by city and the AI recommender. It also showed that rules built from the synthetic file weren't good enough.

## AI inside the product

A reviewer can press **Ask AI for a suggestion**. The model sees the cleaned records, says which is most likely true and why, and may answer "not sure". It can't change a record, and the history keeps both its advice and the person's decision.

## Where the AI was wrong

- **Dates.** Claude first said 39 dates had no safe automatic fix. A closer check showed that the file proves its own formats, because dates like 27-12-2026 can only be day-first. The importer now learns the format from each file.
- **Missing history.** In the first version, a reviewer who kept the old price left no record of that choice, and the house was credited to the wrong source. All 68 tests passed at that point. It was caught by looking at the finished page. A new test covers it.
- **Misleading trend.** The first version called a source "45 points better" based on 2 rows. It now needs at least 10.
- **Wrong credit, twice.** The import report said a person had rejected a row that the rules had left out. Later, saving a price decision credited the house to the wrong source. The tests passed both times. Both showed up while using the live site, and both now have tests.

- **Rejecting real houses.** Claude's first rules removed every price over $5 million and every home over 15,000 square feet. I asked whether $9,999,999 could be real. Both are now compared with the house itself.
- **A tick box that saved the wrong price.** Claude added "Untick any record you don't trust". On 655 Juniper Way, unticking one record left $159,000 on the screen but saved $150,000. I questioned why the box was there, and that exposed the bug. The box is gone, and tests check that what the page shows is what gets saved.
- **The AI helper talked about profit.** It was told to judge only what is true, but on 655 Juniper Way it argued that a higher price "reduces your profit margin". The instructions now rule that out.
- **Old prices that stuck.** If a listing kept its original date, a later price cut or "Sold" was ignored. All 123 tests passed. It was found after I asked for a test with new data, and new tests cover it.
- **A dead Save button.** After a ZIP lookup, saving did nothing. All 123 tests passed. Using the page in a real browser found it.

## How I verified the work

- 149 automated tests. GitHub runs them on SQLite and Postgres after every change.
- Published values are compared with the challenge's clean reference file.
- 50 generated files (7,006 rows) with known answers: 0 wrong merges, 0.5% of true pairs missed.
- 60 deliberately broken files (3,916 requests): no crashes, and no duplicate houses or missing prices in the export.
- I used the live site myself: imported both files, settled a price conflict and merged a misspelled address.
- I checked 1238 Ash Dr by hand: four rows, one with $9,999,999. The app rejected that price, used the $134,000 the other rows agreed on, and explained why.
- [CHECK ONE REAL AI SUGGESTION ON THE LIVE SITE AND SAY WHAT YOU THOUGHT OF IT]

## What I did without AI

- The merge conditions, the review rules, the source rankings and the choice of stack.
- I wouldn't trust AI to set the rules alone. It handles the simple cases well, but it can miss fine details and doesn't cover every scenario.

## Full history

[ADD CHAT LINK, PLUS A LINK FOR ANY OTHER AI TOOL]
