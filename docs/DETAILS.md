# Rules and fixes in detail

Background for the one-page [decision log](DECISION_LOG.md).

## Which source wins

Building facts follow County Records, Legacy, Partner Feed, Agent Listing, Manual Entry. Deal facts follow the newest valid listing date, then Agent Listing first. The county knows the lot size, but the agent knows today's price. If the same source sends the same date again, its latest file wins.

## How I decided when prices are "too different"

A person is asked when any of these is true:

1. **The numbers are far apart.** List price or ARV by more than 15%, rent by more than 25%.
2. **The difference changes the deal.** ARV minus price minus repairs turns from gain to loss, or shrinks by more than half. This is the spread from the Track 1 brief. Two prices 7.5% apart can be a $5,000 gain or a $10,000 loss, which a percentage alone would miss.
3. **Small changes have added up** to more than 15% since the first price or the last one a person confirmed.

I set 15% as a starting point and checked it against real figures afterwards. [Redfin](https://www.redfin.com/news/home-price-cuts-2026/) reports an average cut of 7.3% among sellers who lowered their price (February 2026). [Zillow's](https://zillow.com/z/zestimate) median error for off-market homes is about 7.2%. That measures current value, not after-repair value, but it shows how far estimates can be off. 15% is roughly double both, so normal differences pass and unusual ones are looked at.

The 25% for rent and the "more than half" are my assumptions. With real data I would adjust all of these based on how often reviewers accept what the app flags. Smaller changes are accepted, and listed under "Recent price changes" so nothing is hidden.

## All assumptions

- A different address means a different house, even with identical specs. 119 of the 120 houses share year built and lot size with another address. If those are really the same homes, the merge rule is too strict. The import page points this out.
- The challenge data is synthetic, so I used it to test the rules, not to choose them. The source ranking, for example, follows who would know best in real life (the county knows the building, the newest listing knows the price), not which source had fewer errors in the file.
- Unusual values are judged against the house itself. A price under $10,000 or over $5 million is believed only if the after-repair value supports it, and a home over 15,000 square feet only if it fits on its lot. My first rules rejected all of these. I changed them after asking whether $9,999,999 could be a real house, and noticing a 45,000 square foot house on a 12,540 square foot lot.
- An address without its street type ("1525 Hickory") is completed only when one house fits and its ZIP, year built and lot size agree. A missing unit number always goes to a person.
- The ZIP lookup runs last, after the address is settled, because a lookup on a wrong address gives a wrong ZIP that looks right.
- Limits filter files, not people. A reviewer can enter a price an import would reject, and the history records who did it.
- Dates follow the file's own evidence. Dashed dates in the challenge file are provably day-first (25 rows prove it, none contradict) and slashed dates are month-first (19 to 0). If a file contradicts itself, unclear dates are not guessed.
- "Within 15%" is measured from the smaller number, so record order doesn't matter.
- Each house gets a new ID made from its address, because the incoming IDs can't be trusted.

## Everything that broke, and the fix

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
- "Untick any record you don't trust" could save a different price from the one on the screen. The box is gone, and a test checks that what the page shows is what gets saved.
- Deploying: the first link I copied from Vercel asked visitors to log in. The public address is the project's main domain. The upload from my Mac also skipped hidden files, so I added the test workflow by hand.
