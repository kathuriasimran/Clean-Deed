# AI Log

## Tools I used

- Claude (Opus 5.6): comparing the tracks, analysing the seed data, writing the code and tests, and drafting these documents.
- No other AI tool was used to build it. The app itself can call Gemini or Claude for suggestions.

## Three prompts that mattered

1. **Choosing a track.** I gave Claude the challenge repo. It analysed the messy file before recommending anything and found that IDs are shared by different addresses. I picked Track 3.
2. **The merge policy.** Asked when two records should merge, I wrote the policy myself: four conditions, when to send a pair to review, and which source wins per field. That became `cleaner/rules.py` and `cleaner/match.py`.
3. **"Let's go through the rules one by one."** I questioned each rule with real listings in mind. That led to the high-price and house-size checks, the missing street type rule, the ZIP check by city and the AI recommender. It also showed that rules built from the synthetic file weren't good enough.

## AI inside the product

A reviewer can press **Ask AI for a suggestion**. The model sees the cleaned records, says which is most likely true and why, and may answer "not sure". It can't change a record, and the history keeps both its advice and the person's decision.

## Where the AI was wrong

- **Rejecting real houses.** Claude's first rules removed every price over $5 million. I asked whether $9,999,999 could be real. Prices are now compared with the house itself.
- **A tick box that saved the wrong price.** On 655 Juniper Way, unticking one record left $159,000 on the screen but saved $150,000. I asked why the box was there, and that exposed the bug. The box is gone, and tests check that what the page shows is what gets saved.
- **Old prices that stuck.** A later price cut or "Sold" was ignored if the listing kept its old date. All 123 tests passed. It was found after I asked for a test with new data.
- **The AI helper talked about profit.** It should only judge what is true, but it argued that a higher price "reduces your profit margin". Telling it not to in its instructions didn't work. The real cause was that the app itself sent it a line about the money left over. That line is no longer sent.

More are listed in [DETAILS.md](DETAILS.md).

## How I verified the work

- 151 automated tests. GitHub runs them on SQLite and Postgres after every change.
- Results are compared with the challenge's clean reference file.
- 50 generated files (7,006 rows) with known answers: 0 wrong merges, 0.5% of true pairs missed.
- 60 deliberately broken files: no crashes, and no duplicate houses or missing prices in the export.
- I used the live site myself: imported both files, settled a price conflict and merged a misspelled address.
- I checked 1238 Ash Dr by hand: four rows, one with $9,999,999. The app rejected that price, used the $134,000 the other rows agreed on, and explained why.
- The AI helper was run on the live site with a real Gemini key. Claude read through its answers with these results. It kept $156,000 for 1525 Hickory Ln because three records agreed, recognised MLK Blvd as Martin Luther King JR Blvd, and called $18,500 for a $262,000 house a likely mistake. On 655 Juniper Way it brought up profit, which it shouldn't.

## What I did without AI

- The first version of the merge conditions, review rules and source rankings, and the choice of stack. I worked out later changes to the rules with Claude.
- I wouldn't trust AI to set the rules alone. It handles the simple cases well, but it can miss fine details and doesn't cover every scenario.

## Full history

The full chat with Claude is shared with the submission email.
