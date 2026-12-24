"""Decide whether records are the same house, and which value wins. No database here."""
from itertools import combinations

from rapidfuzz import fuzz

from . import rules
from .clean import split_key

LABELS = {
    "address": "Address", "city": "City", "state": "State", "zip": "ZIP", "property_type": "Property type",
    "beds": "Beds", "baths": "Baths", "sqft": "Square feet", "year_built": "Year built", "lot_sqft": "Lot size",
    "list_price": "List price", "arv_estimate": "ARV estimate", "repair_estimate": "Repair estimate",
    "rent_estimate_monthly": "Monthly rent", "days_listed": "Days listed", "status": "Status", "source": "Source",
    "listed_date": "Listing date",
}
EXACT = ["zip", "property_type", "beds", "baths", "year_built"]
TOLERANCE = {
    "sqft": rules.SIZE_TOLERANCE, "lot_sqft": rules.SIZE_TOLERANCE,
    "list_price": rules.PRICE_TOLERANCE, "arv_estimate": rules.PRICE_TOLERANCE,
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
    for name, limit in TOLERANCE.items():
        if a.get(name) is not None and b.get(name) is not None and difference(a[name], b[name]) > limit:
            low, high = sorted([a[name], b[name]])
            found.append({"field": name, "text": f"{LABELS[name]} differs by {difference(low, high):.0%}: "
                                                 f"{low:,} or {high:,} (limit {limit:.0%})"})
    return found


def group_conflicts(records: list[dict]) -> list[dict]:
    """Check every pair. One conflict sends the whole group to a human."""
    seen = {}
    for a, b in combinations(records, 2):
        for reason in conflicts(a, b):
            seen.setdefault(reason["text"], reason)
    return list(seen.values())


def is_near_duplicate(key_a: str, key_b: str) -> float | None:
    """Similarity (85 to 99.9) if only the street name is slightly different, else None."""
    number_a, street_a, *rest_a = split_key(key_a)
    number_b, street_b, *rest_b = split_key(key_b)
    if number_a != number_b or rest_a != rest_b or street_a == street_b:
        return None
    score = fuzz.ratio(street_a, street_b)
    return score if score >= rules.STREET_SIMILARITY else None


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
