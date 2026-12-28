# CleanDeed

Turns messy property files from five sources into one trusted record per house, and shows what was fixed, what was flagged and what a person still needs to decide.

**Live URL:** https://clean-deed-twnx.vercel.app
**Track:** 3, Messy Property Data
**Video walkthrough:** https://drive.google.com/file/d/1EEeydf6kXPwJhM3ojmw7YSMgOtafIdhH/view?usp=sharing

## The problem

The same house arrives three times with three prices, so every team keeps its own spreadsheet and meetings start with an argument about whose numbers are right. Cleaning the file once doesn't fix that. People need to see why a number was chosen.

## Try it in two minutes

If the samples are already loaded, press **Clear demo data** at the bottom of the home page first.

1. Open the app and press **Week 1, 187 messy rows**. You get 120 houses: 115 ready to export, 5 held because no source has a usable price.
2. Go back to **Imports** and press **Week 2, a smaller update**. It contains a 54% price jump, a misspelled street and conflicting specs.
3. Open **Review** and decide the first item. Click any value in the table to use it, or ask the AI for a suggestion first.
4. Open that house. **History** shows every fix and decision: who, from what, to what, and why.
5. Press **Download clean data** on the home page.

Other things to try in Week 2: 4600 Silver Hill Rd has no ZIP, so its review page suggests one from the US Census (it's a public building with a real address, used only for this demo). 20 MLK Blvd and 20 Martin Luther King Jr Blvd may be one house. 655 Juniper Way has two prices only 6% apart, but one leaves a gain and the other a loss.

You can also upload your own CSV. It needs `address`, `city`, `state`, `list_price` and `source`; other columns are optional.

## Built for real data

The challenge records are synthetic, but I designed CleanDeed as if they were real listings. The rules come from how real estate works; the challenge file is only used to test them. Some features only help with real addresses. For example, the ZIP lookup will usually find no match for a made-up address, and the app then leaves the ZIP blank for a person instead of guessing.

## Key decisions

They are explained in [docs/DECISION_LOG.md](docs/DECISION_LOG.md), with every rule in [docs/DETAILS.md](docs/DETAILS.md). The top four:

1. **The incoming ID is ignored.** In the challenge file, 20 IDs are shared by different addresses.
2. **Four conditions must all hold before rows merge by themselves.** Anything else goes to a person. One of them asks whether the difference would change the investor's deal.
3. **AI recommends, a person decides.** It says which record is most likely true, not which is most profitable, and it can't change anything.
4. **A conflicting row never overwrites a trusted house.** It waits, and the old values stay in the export.

## Architecture

| Part | Choice | Why |
| --- | --- | --- |
| Web | FastAPI with Jinja templates | One language, no build step, works on a phone |
| Database | Postgres (Neon); SQLite locally | Data survives redeploys |
| Hosting | Vercel | Deploys from GitHub |

```
CSV -> clean.py (fix or flag) -> match.py (same house? which value wins?) -> service.py (save, queue, log) -> Postgres
        every number and ranking lives in rules.py, which also feeds the /rules page
        outside.py: AI advice when a person asks (one question, or up to 10 from the list), and a US Census ZIP lookup when a ZIP review opens
```

Tables: `imports`, `records` (each raw row, never changed), `houses` (the golden record), `reviews`, `suggestions` (what the AI advised and whether the person agreed), `audit_logs`.

Cost at this scale: $0 a month. Hosting, database and the AI key are all on free plans, and AI suggestions are capped at 100 a day.

## Running locally

Python 3.12 or newer.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app:app --reload           # http://localhost:8000
```

| Environment variable | Needed? | Without it |
| --- | --- | --- |
| `DATABASE_URL` | On Vercel | Locally, the app uses a SQLite file |
| `ANTHROPIC_API_KEY` | No | The "Ask AI" buttons are hidden and everything else works |
| `GEMINI_API_KEY` | No | A free alternative to the key above, used only if that one is not set. On the free tier Google may use what is sent to improve its products, so it is fine for this made-up data but not for real records |
| `AI_MODEL` | No | Uses the model named in `rules.py` |

## Tests

```bash
pytest                             # 151 tests: cleaning, matching, workflow, web pages
python scripts/evaluate.py         # matching accuracy on generated files with known answers
```

One test compares our output with the challenge's clean reference file. The AI and the ZIP lookup are replaced by stand-ins in the tests. Set `TEST_DATABASE_URL` to run the suite on Postgres.

`evaluate.py` result on 50 generated files (7,006 rows, 4,004 true duplicate pairs):

| Outcome | Pairs |
| --- | --- |
| Merged correctly | 3,254 (81.3%) |
| Sent to a person | 730 (18.2%) |
| Missed | 20 (0.5%) |
| **Merged wrongly** | **0** |

The same AI wrote the generator and the rules, so treat this as a check for mistakes, not as proof for real feeds.

## AI usage

See [docs/AI_LOG.md](docs/AI_LOG.md). The full AI chat history is shared with the submission email.

## Known limitations

- There is no login. Anyone with the link can decide reviews, edit houses or clear the demo, and reviewer names are typed, not verified.
- A typo in the house number itself is not caught: 1525 and 1527 are treated as different houses on purpose.
- A ZIP from the wrong city is noticed only when the app already knows at least five houses in both cities. If the city is the wrong part, remove the house and import it again.
- AI suggestions can be wrong. The Review page shows how often people agreed with them.
- The money left over is a rough estimate. It leaves out selling, loan and holding costs.
- A misspelled address inside an unresolved conflict is compared with its near-match only after the conflict is decided.
- An import can't be rolled back yet. Bad files are held before they touch anything instead.
- Files are limited to 4 MB and 5,000 rows.
