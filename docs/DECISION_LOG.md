# Decision Log

The longer version, with every rule, source and fix, is in [DETAILS.md](DETAILS.md).

## The user and the problem, in my own words

A manager at a property company gets files from five sources that disagree. Success is importing a file and knowing, on one screen, what arrived, what was fixed, what needs a decision, and which source to push back on.

## Five decisions I made

1. **Product: when rows merge by themselves.** Only when the address, ZIP, building and deal all agree. **Options:** match on ID; match on address alone; have a person confirm everything. **Why:** 20 IDs belong to more than one address, address alone hides price conflicts, and confirming everything doesn't scale. A wrong merge is worse than an extra question.
2. **Product: impossible values are removed, doubtful ones are questioned.** A $12 price is treated as missing. A price that is 7% of the after-repair value needs a person. **Options:** reject any imperfect row; accept everything with warnings. **Why:** a missing ZIP and a $12 price are not the same size of problem.
3. **AI: it recommends, a person decides.** It says which record is most likely true, not which is most profitable. **Options:** no AI; let AI merge. **Why:** AI can see that MLK Blvd is Martin Luther King Jr Blvd, but a silent mistake would cost trust.
4. **Technical: Python, FastAPI and server-rendered pages.** Raw rows never change, and every change is saved with its history. **Options:** React; Java Spring Boot. **Why:** it's the stack I can explain best, with no separate front end to keep in sync.
5. **Hosting: Vercel with Neon Postgres.** **Options:** a single server; SQLite on the host. **Why:** it deploys from GitHub, and a separate database keeps the data when the app is redeployed.

## Assumptions

- **The data is synthetic, but the rules must fit real listings.** I used the file to test the rules, not to choose them.
- **A different address is a different house**, even with identical specs. If that's wrong, the merge rule is too strict.
- **A price difference over 15% needs a person.** That is about double the average price cut Redfin reports (7.3%). It's a starting point. Real reviewer decisions should tune it.

## What I cut

- **Login, import rollback and a screen for editing rules.** The core flow works without them.
- **AI guesses for missing beds, baths or sizes.** 4347 Ash Ave arrived as 45,000 sq ft. An extra zero would mean 4,500, but the clean file says 2,917.
- **AI merging records by itself.** One silent mistake would cost more than the time it saves.

## What broke

- **A price drop was ignored** when the listing kept its old date. Found by testing with new data. The latest file now wins.
- **A tick box could save $150,000 while the screen said $159,000.** Found by asking why the box was there. It's gone.
- **The Save button did nothing after a ZIP lookup.** All tests passed. Found by using the page in a browser.
- **The first Vercel link asked visitors to log in.** The project's main address is the public one.

## Hosting and cost

Vercel, Neon and a Gemini key, all on free plans: $0 a month at this scale. If 1,000 people used it tomorrow, imports would slow down first, because only one change is written at a time to prevent double merges. The missing login would be the bigger problem.

## If I had one more week

1. Login with role-based access, because the history is only as reliable as the names in it. A viewer can look and download, a reviewer can import files and answer questions, and an admin can also manage users, change the rules and clear data.
2. Import rollback, because a bad file can still get past the checks.
3. Limits tuned from reviewers' real decisions, because 15% is not a proven number.
