# Decision Log

## The user and the problem, in my own words

A manager at a property company gets files from five sources that disagree. Success is importing a file and knowing, on one screen, what arrived, what was fixed, what needs a decision, and which source to push back on.

## Five decisions I made

1. **Decision (product):** Rows merge by themselves only if all four conditions hold: exact cleaned address, compatible ZIP, no contradicting specs (sizes within 5%), and list price and ARV within 15%. **Options:** match on ID; match on address alone; have a person confirm everything. **Why:** 20 IDs in the file belong to more than one address, address alone would hide real price conflicts, and confirming everything doesn't scale. A wrong merge is worse than an extra question.
2. **Decision (product):** The winning source depends on the field. Building facts follow County Records, Legacy, Partner Feed, Agent Listing, Manual Entry. Deal facts follow the newest valid listing date, then Agent Listing first. **Options:** one ranking for everything; newest always wins. **Why:** the county knows the lot size, but the agent knows today's price.
3. **Decision (product):** Impossible values are removed, doubtful ones are questioned. A $12 price is treated as missing. A price at 7% of ARV is kept but needs a person to confirm it. A missing ZIP is flagged but doesn't block the export. **Options:** reject any imperfect row; accept everything with warnings. **Why:** a missing ZIP and a $12 price are not the same size of problem.
4. **Decision (technical):** Python with FastAPI and server-rendered pages. Raw rows are never changed, and every change writes a history entry in the same transaction. **Options:** a React front end; Java Spring Boot. **Why:** it's the stack I can explain best, and there is no separate front end to build or keep in sync.
5. **Decision (hosting):** Vercel with Neon Postgres. **Options:** Render; a server with SQLite. **Why:** it deploys from GitHub, both have free plans, and a separate database keeps data through redeploys. The app refuses to start on Vercel without a database, because files saved there would disappear.

## Assumptions

- A different address means a different house, even with identical specs. 119 of the 120 houses share year built and lot size with another address. If those are really the same homes, the merge rule is too strict. The import page points this out.
- The brief gives no price limits, so they come from the data. Normal prices in the challenge file run from $94,000 to $428,000, and the bad ones are $12, $1,200 and $9,999,999. A price under $10,000 is treated as impossible. A price over $5 million is believed only if the after-repair value supports it, because $9,999,999 could be a real luxury home. My first rule rejected every price over $5 million, and I changed it after asking whether such a price could be real.
- Limits filter files, not people. A reviewer can enter a price an import would reject, and the history records who did it.
- Dates follow the file's own evidence. Dashed dates in the challenge file are provably day-first (25 rows prove it, none contradict) and slashed dates are month-first (19 to 0). If a file contradicts itself, unclear dates are not guessed.
- "Within 15%" is measured from the smaller number, so record order doesn't matter.
- Each house gets a new ID made from its address, because the incoming IDs can't be trusted.

## What I cut

- Login and roles, import rollback, and a screen for editing rules. The core flow works without them.
- AI match suggestions. Fixed rules can be explained and tested, and near matches already go to a person.

## What broke

- A misspelled address in a new file pulled an already trusted house out of the export. Now only the newcomer is held.
- Choosing to keep the old price left no trace in the history. Now every choice is recorded, even when nothing changes.
- The source trend said "45 points better" based on 2 rows. It now needs at least 10 rows in both files.
- The import report said a person had rejected a row that the rules had left out. The tests passed; it showed up on the live page.
- Keeping the old price on 1525 Hickory Ln credited the house to County Records instead of the agent, who had the newest record with that price. This also showed up on the live site. A new test covers it.
- Deploying: the first link I copied from Vercel asked visitors to log in. The public address is the project's main domain. The upload from my Mac also skipped hidden files, so I added the test workflow by hand.

## Hosting and cost

Vercel and Neon free plans, $0 a month at this scale. If 1,000 people used it tomorrow, imports would slow down first, because only one change is written at a time to prevent double merges. Next would be the houses page, which loads every house before searching. The missing login would be a bigger problem than either.

## If I had one more week

1. Login and roles, because the history is only as reliable as the names in it.
2. Import rollback, because a bad file can still pass the 30% check.
3. An edit button on settled houses and bulk actions in the review queue, because automatic choices can be wrong and 50 decisions one by one is slow.
