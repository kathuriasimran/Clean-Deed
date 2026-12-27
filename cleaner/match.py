"""Decide whether records are the same house, and which value wins. No database here."""
from itertools import combinations

from rapidfuzz import fuzz

from . import rules
from .clean import has_street_type, split_key

LABELS = {
    "address": "Address", "city": "City", "state": "State", "zip": "ZIP", "property_type": "Property type",
    "beds": "Beds", "baths": "Baths", "sqft": "Square feet", "year_built": "Year built", "lot_sqft": "Lot size",
    "list_price": "List price", "arv_estimate": "After-repair value", "repair_estimate": "Repair estimate",
    "rent_estimate_monthly": "Monthly rent", "days_listed": "Days listed", "status": "Status", "source": "Source",
    "listed_date": "Listing date",
}
EXACT = ["zip", "property_type", "beds", "baths"]
TOLERANCE = {
    "sqft": rules.SIZE_TOLERANCE, "lot_sqft": rules.SIZE_TOLERANCE,
    "list_price": rules.PRICE_TOLERANCE, "arv_estimate": rules.PRICE_TOLERANCE,
    "rent_estimate_monthly": rules.RENT_TOLERANCE,
}


def difference(a: float, b: float) -> float:
    """Gap relative to the smaller value, so the order of the records doesn't matter."""
    return abs(a - b) / min(a, b) if min(a, b) else float(a != b)


def conflicts(a: dict, b: dict) -> list[dict]:
    """Reasons two records at the same address may not merge by themselves. A blank never conflicts."""
    found = []
    for name in EXACT:
        if a.get(name) is not None and b.get(name) is not None and a[name] != b[name]:
            found.append({"field": name, "text": f"{LABELS[name]} disagrees: {a[name]} or {b[name]}"})
    years = [r["year_built"] for r in (a, b) if r.get("year_built") is not None]
    if len(years) == 2 and abs(years[0] - years[1]) > rules.YEAR_TOLERANCE:
        found.append({"field": "year_built", "text": f"Year built disagrees: {years[0]} or {years[1]}"})
    for name, limit in TOLERANCE.items():
        if a.get(name) is not None and b.get(name) is not None and difference(a[name], b[name]) > limit:
            low, high = sorted([a[name], b[name]])
            found.append({"field": name, "text": f"{LABELS[name]} differs by {difference(low, high):.0%}: "
                                                 f"{low:,} or {high:,} (limit {limit:.0%})"})
    spreads = [spread(a), spread(b)]
    if None not in spreads and changes_the_deal(*spreads):
        low, high = sorted(spreads)
        field = next(f for f in ("list_price", "repair_estimate", "arv_estimate") if a[f] != b[f])
        found.append({"field": field, "text": f"The money left over changes: {money(high)} or {money(low)} left after price and repairs"})
    return found


def spread(data: dict) -> float | None:
    """Estimated money left over: after-repair value minus price minus repairs. Leaves out selling and loan costs."""
    values = [data.get(f) for f in ("arv_estimate", "list_price", "repair_estimate")]
    return None if None in values else values[0] - values[1] - values[2]


def changes_the_deal(a: float, b: float) -> bool:
    low, high = sorted([a, b])
    return high > 0 and (low <= 0 or low < high * rules.SPREAD_DROP)


def money(amount: float) -> str:
    return f"{'-' if amount < 0 else ''}${abs(amount):,.0f}"


def group_conflicts(records: list[dict]) -> list[dict]:
    """Check every pair. One conflict sends the whole group to a human."""
    seen = {}
    for a, b in combinations(records, 2):
        for reason in conflicts(a, b):
            seen.setdefault(reason["text"], reason)
    return list(seen.values())


def same_details(a: dict, b: dict) -> bool:
    """ZIP, year built and lot size are all known and agree. Strong evidence, but never proof on its own."""
    if any(r.get(f) is None for r in (a, b) for f in ("zip", "year_built", "lot_sqft")):
        return False
    return (a["zip"] == b["zip"] and abs(a["year_built"] - b["year_built"]) <= rules.YEAR_TOLERANCE
            and difference(a["lot_sqft"], b["lot_sqft"]) <= rules.SIZE_TOLERANCE)


def missing_street_type(short: str, full: str) -> bool:
    """'hickory' against 'hickory ln'."""
    return not has_street_type(short) and has_street_type(full) and full.rsplit(" ", 1)[0] == short


def is_near_duplicate(key_a: str, key_b: str, a: dict | None = None, b: dict | None = None) -> str | None:
    """Why two different addresses might be one house, or None. A person always decides."""
    number_a, street_a, unit_a, *place_a = split_key(key_a)
    number_b, street_b, unit_b, *place_b = split_key(key_b)
    if number_a != number_b or place_a != place_b:
        return None
    if street_a == street_b:
        return "One address has a unit number and the other doesn't" if bool(unit_a) != bool(unit_b) else None
    if unit_a != unit_b:
        return None
    if missing_street_type(street_a, street_b) or missing_street_type(street_b, street_a):
        return "One address is missing its street type"
    digits_a, digits_b = ("".join(c for c in s if c.isdigit()) for s in (street_a, street_b))
    score = fuzz.ratio(street_a, street_b)
    if score >= rules.STREET_SIMILARITY and digits_a == digits_b:  # 12th Ave and 13th Ave are two streets
        return f"Street names are {score:.0f}% similar"
    if a and b and same_details(a, b):
        return "The street names differ, but house number, ZIP, year built and lot size agree"
    return None


def fuller_address(key_a: str, key_b: str) -> bool:
    """True when A has a street type or unit that B is missing."""
    _, street_a, unit_a, *_ = split_key(key_a)
    _, street_b, unit_b, *_ = split_key(key_b)
    return missing_street_type(street_b, street_a) or (street_a == street_b and bool(unit_a) and not unit_b)


def _rank(source: str, priority: list[str]) -> int:
    return priority.index(source) if source in priority else len(priority)


def survivorship(records: list[dict], overrides: dict | None = None) -> tuple[dict, dict]:
    """Combine records of one house. Returns (golden values, {field: why it won})."""
    overrides = overrides or {}
    golden = {"city": records[0]["city"], "state": records[0]["state"]}
    why = {}
    for name in rules.PHYSICAL_FIELDS + rules.MARKET_FIELDS:
        having = [r for r in records if r.get(name) is not None]
        if name in overrides:
            golden[name], why[name] = overrides[name], "Chosen by a reviewer"
            same = [r for r in having if r[name] == overrides[name]]
            if name == "list_price" and same:  # credit the best-ranked source that had this price
                golden["source"] = min(same, key=_market_order)["source"]
            continue
        if not having:
            golden[name] = None
            continue
        if name in rules.PHYSICAL_FIELDS:
            winner = min(having, key=lambda r: (_rank(r["source"], rules.PHYSICAL_PRIORITY), _newest_first(r)))
            reason = f"{winner['source']} ranks highest for physical facts"
        else:
            winner = min(having, key=_market_order)
            newest = [r for r in having if r.get("listed_date") == winner.get("listed_date")]
            if winner.get("listed_date") and len(newest) == 1:
                reason = f"{winner['source']} has the newest valid listing date ({winner['listed_date']})"
            elif len({r["source"] for r in newest}) == 1:
                reason = f"{winner['source']} sent more than one value for the same listing date, so its latest file counts"
            else:
                reason = f"Dates tie or are missing, and {winner['source']} ranks highest for market facts"
        golden[name] = winner[name]
        values = {r[name] for r in having}
        if len(having) == 1 and len(records) > 1:
            why[name] = f"Only {winner['source']} had a usable value"
        elif len(values) > 1:
            why[name] = reason
        if name == "list_price":
            golden["source"] = winner["source"]
    golden.setdefault("source", min(records, key=_newest_first)["source"])
    return golden, why


def _newest_first(record: dict) -> int:
    value = record.get("listed_date")
    return -int(value.replace("-", "")) if value else 0


def _market_order(record: dict) -> tuple[int, int]:
    return _newest_first(record), _rank(record["source"], rules.MARKET_PRIORITY)


def suspicious_price(data: dict) -> str | None:
    price, arv = data.get("list_price"), data.get("arv_estimate")
    if not price or not arv:
        return None
    low, high = rules.SUSPICIOUS_PRICE_TO_ARV
    if low <= price / arv <= high:
        return None
    return f"List price {price:,} is {price / arv:.0%} of the after-repair value {arv:,}"
