# CleanDeed

Turns messy property files from five sources into one trusted record per house, and shows what was fixed, what was flagged and what a person still needs to decide.

**Live URL:** https://clean-deed.vercel.app
**Track:** 3, Messy Property Data
**Video walkthrough:** [ADD VIDEO LINK]

## The problem

The same house arrives three times with three prices, so every team keeps its own spreadsheet and meetings start with an argument about whose numbers are right. Cleaning the file once doesn't fix that. People need to see why a number was chosen.

## Try it in two minutes

If the samples are already loaded, press **Clear demo data** at the bottom of the home page first.

1. Open the app and press **Week 1, 187 messy rows**. You get 120 houses: 115 ready to export, 5 held because no source has a usable price.
2. Go back to **Imports** and press **Week 2, a smaller update**. It contains a 54% price jump, a misspelled street and conflicting specs.
3. Open **Review** and decide the first item. Click any value in the table to use it.
4. Open that house. **History** shows every fix and decision: who, from what, to what, and why.
5. Press **Download clean data** on the Houses page.

You can also upload your own CSV. It needs `address`, `city`, `state`, `list_price` and `source`; other columns are optional.

## Key decisions

The full list is in [docs/DECISION_LOG.md](docs/DECISION_LOG.md). The top three:

1. **The incoming ID is ignored.** In the challenge file, 20 IDs are shared by different addresses.
2. **Four conditions must all hold before rows merge by themselves.** Anything else goes to a person.
3. **A conflicting row never overwrites a trusted house.** It waits, and the old values stay in the export.

## Architecture

| Part | Choice | Why |
| --- | --- | --- |
| Web | FastAPI with Jinja templates | One language, no build step, works on a phone |
| Database | Postgres (Neon); SQLite locally | Data survives redeploys |
| Hosting | Vercel | Deploys from GitHub |

```
CSV -> clean.py (fix or flag) -> match.py (same house? which value wins?) -> service.py (save, queue, log) -> Postgres
        every number and ranking lives in rules.py, which also feeds the /rules page
```

Tables: `imports`, `records` (each raw row, never changed), `houses` (the golden record), `reviews`, `audit_logs`.

Cost at this scale: $0 a month on the free plans.

## Running locally

Python 3.12 or newer.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app:app --reload           # http://localhost:8000
```

`DATABASE_URL` is the only environment variable. Without it, the app uses a local SQLite file.

## Tests

```bash
pytest                             # 72 tests: cleaning, matching, workflow, web pages
python scripts/evaluate.py         # matching accuracy on generated files with known answers
```

One test compares our output with the challenge's clean reference file. Set `TEST_DATABASE_URL` to run the suite on Postgres.

`evaluate.py` result on 50 generated files (7,006 rows, 4,004 true duplicate pairs):

| Outcome | Pairs |
| --- | --- |
| Merged correctly | 3,265 (81.5%) |
| Sent to a person | 721 (18.0%) |
| Missed | 18 (0.4%) |
| **Merged wrongly** | **0** |

The same AI wrote the generator and the rules, so treat this as a check for mistakes, not as proof for real feeds.

## AI usage

See [docs/AI_LOG.md](docs/AI_LOG.md). Full transcript: [ADD CHAT LINK]

## Known limitations

- There is no login. Anyone with the link can decide reviews or clear the demo, and reviewer names are typed, not verified.
- A typo in the house number itself is not caught: 1525 and 1527 are treated as different houses on purpose.
- ZIP codes are checked against the state for TX, GA, MO, TN and IN only.
- A misspelled address inside an unresolved conflict is compared with its near-match only after the conflict is decided.
- An import can't be rolled back yet. Bad files are held before they touch anything instead.
- Files are limited to 4 MB and 5,000 rows.
