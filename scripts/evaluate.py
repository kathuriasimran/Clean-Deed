"""How good is the matching on data it has never seen?

Builds messy files where the true house behind every row is known, imports them, and compares.
Run: python scripts/evaluate.py [number of files]
"""
import csv
import io
import random
import sys
from collections import defaultdict
from datetime import date, timedelta
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from sqlalchemy import select  # noqa: E402

from cleaner import service  # noqa: E402
from cleaner.models import House, Record, Review, make_sessions  # noqa: E402

CITIES = [("Tulsa", "OK", "741"), ("Phoenix", "AZ", "850"), ("Fort Wayne", "IN", "468"), ("San Antonio", "TX", "782"), ("Saint Louis", "MO", "631")]
STREETS = ["Birch", "Larkspur", "Cottonwood", "Meadowbrook", "Pecan Grove", "Stonegate", "Whitfield", "Harvest Moon", "Juniper", "Canyon"]
SUFFIX = [("St", "Street"), ("Ave", "Avenue"), ("Ln", "Lane"), ("Blvd", "Boulevard"), ("Ct", "Court")]
SOURCES = ["county_records", "LEGACY", "Partner Feed", "agent spreadsheet", "manual entry"]


def make_file(rng, size=80):
    houses, seen = [], set()
    while len(houses) < size:
        if houses and rng.random() < .3:  # the neighbour: same street, next number, often the same specs and ID
            house = {**rng.choice(houses)}
            house["number"] += 2
        else:
            city, state, prefix = rng.choice(CITIES)
            arv = rng.randrange(120, 500) * 1000
            house = dict(number=rng.randrange(100, 9900), street=rng.choice(STREETS), suffix=rng.choice(SUFFIX), city=city, state=state,
                         zip=f"{prefix}{rng.randrange(10, 99)}", type=rng.choice(["Single Family", "Duplex", "Townhouse"]), beds=rng.randrange(1, 6),
                         baths=rng.choice([1, 1.5, 2, 2.5, 3]), sqft=rng.randrange(700, 4000), year=rng.randrange(1940, 2020),
                         lot=rng.randrange(3000, 15000), arv=arv, price=int(arv * rng.uniform(.5, .85)), id=f"P{rng.randrange(1, 40):03}")
        place = (house["number"], house["street"], house["suffix"], house["city"])
        if place not in seen:
            seen.add(place)
            houses.append(house)
    rows = []
    for truth, h in enumerate(houses):
        for _ in range(rng.choice([1, 1, 2, 3])):
            street, typo = h["street"], rng.random() < .04
            if typo:
                cut = rng.randrange(1, len(street) - 1)
                street = street[:cut] + street[cut + 1:]
            address = f"{h['number']} {street} {rng.choice(h['suffix'])}"
            day = date(2026, 1, 1) + timedelta(days=rng.randrange(340))
            price, jump = int(h["price"] * rng.uniform(.98, 1.02)), rng.random() < .04
            row = dict(id=h["id"], address=rng.choice([address, address.upper(), address.lower(), address + " "]),
                       city=rng.choice([h["city"], h["city"], h["city"].upper(), h["city"].replace("Fort", "Ft").replace("Saint", "St")]), state=h["state"],
                       zip=rng.choice([h["zip"]] * 8 + ["", h["zip"][:4], h["zip"] + "-1234"]), property_type=h["type"], beds=rng.choice([h["beds"]] * 9 + [""]),
                       baths=rng.choice([h["baths"]] * 9 + [""]), sqft=rng.choice([h["sqft"]] * 9 + [f"{h['sqft']:,} sqft", 99000]), year_built=h["year"], lot_sqft=h["lot"],
                       list_price=int(price * 1.5) if jump else rng.choice([price] * 9 + [f"${price:,}.0", 12]), arv_estimate=h["arv"], repair_estimate=20000,
                       rent_estimate_monthly=1800, days_listed=10, status="Active", source=rng.choice(SOURCES),
                       listed_date=rng.choice([day.isoformat(), day.strftime("%d-%m-%Y"), day.strftime("%m/%d/%Y")]))
            rows.append((truth, row))
    rng.shuffle(rows)
    out = io.StringIO()
    writer = csv.DictWriter(out, list(rows[0][1]))
    writer.writeheader()
    writer.writerows(r for _, r in rows)
    return [t for t, _ in rows], out.getvalue().encode()


def main(files):
    total = defaultdict(int)
    sessions = make_sessions("sqlite://")
    for seed in range(files):
        truth, content = make_file(random.Random(seed))
        with sessions() as db:
            service.reset(db)
            batch = service.import_file(db, f"{seed}.csv", content, date(2026, 12, 23))
            if batch.status == "held":
                raise SystemExit("A generated file was held; the generator is too noisy.")
            records = list(db.scalars(select(Record).order_by(Record.row_number)))
            near = {frozenset((r.house, r.other_house)) for r in db.scalars(select(Review).where(Review.kind == "near"))}
            total["rows"] += len(records)
            for (ta, a), (tb, b) in combinations(zip(truth, records), 2):
                same = ta == tb
                merged = a.house == b.house and a.status == b.status == "used"
                asked = (a.house == b.house and "review" in (a.status, b.status)) or frozenset((a.house, b.house)) in near
                total["true pairs"] += same
                total["merged right"] += same and merged
                total["merged WRONG"] += merged and not same
                total["sent to a person, really the same"] += same and asked
                total["sent to a person, really different"] += asked and not same
                total["missed"] += same and not merged and not asked
    print(f"{files} files, {total.pop('rows')} rows")
    for name, n in total.items():
        print(f"{name:38}{n:7}" + (f"  {n / total['true pairs']:.1%} of true pairs" if name in ("merged right", "sent to a person, really the same", "missed") else ""))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 50)
