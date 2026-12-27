# Decision Log

## The user and the problem, in my own words

A manager at a property company gets files from five sources that disagree. Success is importing a file and knowing, on one screen, what arrived, what was fixed, what needs a decision, and which source to push back on.

## Five decisions I made

1. **Decision (product):** Rows merge by themselves only if all four conditions hold: same cleaned address, compatible ZIP, same building (sizes within 5%, year built within one), and same deal. **Options:** match on ID; match on address alone; have a person confirm everything. **Why:** 20 IDs in the file belong to more than one address, address alone would hide real price conflicts, and confirming everything doesn't scale. A wrong merge is worse than an extra question.
2. **Decision (product):** The winning source depends on the field. Building facts follow County Records, Legacy, Partner Feed, Agent Listing, Manual Entry. Deal facts follow the newest valid listing date, then Agent Listing first. **Options:** one ranking for everything; newest always wins. **Why:** the county knows the lot size, but the agent knows today's price.
3. **Decision (product):** Impossible values are removed, doubtful ones are questioned. A $12 price is treated as missing. A price at 7% of ARV is kept but needs a person to confirm it. A missing ZIP is flagged but doesn't block the export. **Options:** reject any imperfect row; accept everything with warnings. **Why:** a missing ZIP and a $12 price are not the same size of problem.
4. **Decision (technical):** Python with FastAPI and server-rendered pages. Raw rows are never changed, and every change writes a history entry in the same transaction. **Options:** a React front end; Java Spring Boot. **Why:** it's the stack I can explain best, and there is no separate front end to build or keep in sync.
5. **Decision (AI):** AI recommends and a person decides. It explains which record is most likely true. **Options:** no AI in the product; let AI merge records; let AI pick the most profitable value. **Why:** AI can weigh evidence and spot that MLK Blvd is Martin Luther King Jr Blvd. Picking the most profitable value would favour the lowest price even when it's wrong, and the brief asks for data people can trust. Every suggestion is saved next to the person's decision, so its record can be checked.

Hosting is Vercel with Neon Postgres: it deploys from GitHub, both have free plans, and a separate database keeps data through redeploys. The app refuses to start on Vercel without a database, because files saved there would disappear.

## How I decided when prices are "too different"

A person is asked when any of these is true:

1. **The numbers are far apart.** List price or ARV by more than 15%, rent by more than 25%.
2. **The difference changes the deal.** ARV minus price minus repairs turns from gain to loss, or shrinks by more than half. This is the spread from the Track 1 brief. Two prices 7.5% apart can be a $5,000 gain or a $10,000 loss, which a percentage alone would miss.
3. **Small changes have added up** to more than 15% since the first price or the last one a person confirmed.

I set 15% as a starting point and checked it against real figures afterwards. [Redfin](https://www.redfin.com/news/home-price-cuts-2026/) reports an average cut of 7.3% among sellers who lowered their price (February 2026). [Zillow's](https://zillow.com/z/zestimate) median error for off-market homes is about 7.2%. That measures current value, not after-repair value, but it shows how far estimates can be off. 15% is roughly double both, so normal differences pass and unusual ones are looked at.

The 25% for rent and the "more than half" are my assumptions. With real data I would adjust all of these based on how often reviewers accept what the app flags. Smaller changes are accepted, and listed under "Recent price changes" so nothing is hidden.

## Assumptions

- A different address means a different house, even with identical specs. 119 of the 120 houses share year built and lot size with another address. If those are really the same homes, the merge rule is too strict. The import page points this out.
- The challenge data is synthetic, so I used it to test the rules, not to choose them. The source ranking, for example, follows who would know best in real life (the county knows the building, the newest listing knows the price), not which source had fewer errors in the file.
- Unusual values are judged against the house itself. A price under $10,000 or over $5 million is believed only if the after-repair value supports it, and a home over 15,000 square feet only if it fits on its lot. My first rules rejected all of these. I changed them after asking whether $9,999,999 could be a real house, and noticing a 45,000 square foot house on a 12,540 square foot lot.
- An address without its street type ("1525 Hickory") is completed only when one house fits and its ZIP, year built and lot size agree. A missing unit number always goes to a person.
- The ZIP lookup runs last, after the address is settled, because a lookup on a wrong address gives a wrong ZIP that looks right.
- Limits filter files, not people. A reviewer can enter a price an import would reject, and the history records who did it.
- Dates follow the file's own evidence. Dashed dates in the challenge file are provably day-first (25 rows prove it, none contradict) and slashed dates are month-first (19 to 0). If a file contradicts itself, unclear dates are not guessed.
- "Within 15%" is measured from the smaller number, so record order doesn't matter.
- Each house gets a new ID made from its address, because the incoming IDs can't be trusted.

## What I cut

- Login and roles, import rollback, and a screen for editing rules. The core flow works without them.
- AI guesses for missing beds, baths or sizes. A guess would look like a fact. 4347 Ash Ave arrived as 45,000 sq ft; an extra zero would mean 4,500, but the clean file says 2,917.
- Letting AI act by itself, and asking about every small price change. Both would cost trust: one through silent mistakes, the other because people stop reading.

## What broke

- A misspelled address in a new file pulled an already trusted house out of the export. Now only the newcomer is held.
- Choosing to keep the old price left no trace in the history. Now every choice is recorded, even when nothing changes.
- The source trend said "45 points better" based on 2 rows. It now needs at least 10 rows in both files.
- The import report said a person had rejected a row that the rules had left out. The tests passed; it showed up on the live page.
- Keeping the old price on 1525 Hickory Ln credited the house to County Records instead of the agent, who had the newest record with that price. This also showed up on the live site. A new test covers it.
- After a ZIP lookup, the Save button did nothing, because the form was sent to the wrong address. All 123 tests passed. It showed up when the page was used in a real browser, and a test now covers it.
- A later file with a lower price or "Sold", but the same listing date, was ignored. Real listings often keep their first date. Now, when the date and source tie, the latest file wins.
- The same records in a new file brought back questions a person had already answered. Now the answer is remembered until a record says something new.
- Merging two spellings could keep the misspelled one. Now the person picks the right address.
- Removing a house had no warning and no way back. Now it asks first, and a removed house can be put back. Anything that was in doubt is asked again.
- A first-time user could not tell why a value was blank. Now the page shows what the file said and why it was not used.
- The first city view drew one small house per record, which meant nothing with thousands of houses. Now each building is a city, and the lists come in pages. Tested locally with about 20,000 rows in 30 cities.
- Deploying: the first link I copied from Vercel asked visitors to log in. The public address is the project's main domain. The upload from my Mac also skipped hidden files, so I added the test workflow by hand.

## Hosting and cost

Vercel and Neon free plans, $0 a month at this scale. If 1,000 people used it tomorrow, imports would slow down first, because only one change is written at a time to prevent double merges. The missing login would be a bigger problem than that.

## If I had one more week

1. Login and roles, because the history is only as reliable as the names in it.
2. Import rollback, because a bad file can still pass the 30% check.
3. Tune the limits from reviewers' real decisions, because 15% is a starting point and not a proven number.
