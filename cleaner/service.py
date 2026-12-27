"""The workflow: import a file, build golden records, queue decisions, apply decisions, export.

Three promises this module keeps:
  1. A raw row is never changed or deleted.
  2. A conflicting row never overwrites a trusted house; it waits for a human.
  3. Every change writes an audit entry in the same transaction.
"""
import csv
import hashlib
import io
from collections import Counter, defaultdict
from datetime import date, timedelta

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session

from . import outside, rules
from .clean import (ISSUE_LABELS, PROPERTY_TYPES, STATUSES, canonical_address, check_number, check_zip, clean_rows,
                    display_address, find_label, has_street_type, read_csv, split_key)
from .match import (LABELS, conflicts, difference, fuller_address, group_conflicts, is_near_duplicate,
                    missing_street_type, money, same_details, survivorship, suspicious_price)
from .models import Audit, House, Import, Record, Review, Suggestion, house_id, now

SYSTEM = "System"
KINDS = {"conflict": "Records disagree", "near": "Possible same house", "price": "Price needed", "zip": "Doubtful ZIP",
         "gap": "Missing details"}
BLOCKING = ("near", "price")  # these keep a new house out of the clean export until decided
EDITABLE = ["zip", "property_type", "beds", "baths", "sqft", "year_built", "lot_sqft", "list_price",
            "arv_estimate", "repair_estimate", "rent_estimate_monthly", "days_listed", "status"]


class UserError(ValueError):
    """Something the user can fix. The message is shown as is."""


class AlreadyImported(UserError):
    def __init__(self, import_id):
        super().__init__("This exact file was already imported.")
        self.import_id = import_id


def lock(db: Session):
    """One writer at a time, so two imports can't create or change the same house at once."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(727001)"))


def log(db, action, reason, actor=SYSTEM, house=None, import_id=None, row=None, field=None, old=None, new=None):
    show = lambda v: None if v is None else str(v)
    db.add(Audit(actor=actor, action=action, reason=reason, house=house, import_id=import_id, row_number=row,
                 field=field, old=show(old), new=show(new)))


# ------------------------------------------------------------------------------ import
def import_file(db: Session, filename: str, content: bytes, today: date | None = None) -> Import:
    rows = read_csv(content)
    lock(db)
    digest = hashlib.sha256(content).hexdigest()
    same = db.scalar(select(Import).where(Import.sha256 == digest, Import.status != "discarded"))
    if same:
        raise AlreadyImported(same.id)

    known = {(split_key(k)[3], split_key(k)[4]) for k in db.scalars(select(House.key).where(House.status == "active"))}
    cleaned = clean_rows(rows, today or date.today(), known)

    good = [not any(i["severity"] != "fixed" for i in c.issues) for c in cleaned]
    by_source = defaultdict(lambda: {"rows": 0, "good": 0})
    for c, ok in zip(cleaned, good):
        by_source[c.data["source"]]["rows"] += 1
        by_source[c.data["source"]]["good"] += ok
    unusable = sum(c.key is None or c.data["list_price"] is None for c in cleaned) / len(cleaned)
    held = unusable > rules.HOLD_IMPORT_ABOVE

    batch = Import(filename=filename[:200], sha256=digest, status="held" if held else "done", rows=len(rows),
                   score=100 * sum(good) / len(good), source_scores=dict(by_source),
                   note=f"{unusable:.0%} of rows have no usable address or price" if held else "")
    db.add(batch)
    db.flush()
    records = []
    for c in cleaned:
        records.append(Record(import_id=batch.id, row_number=c.row_number, raw=c.raw, data=c.data, issues=c.issues,
                              house=house_id(c.key) if c.key else None, status="waiting" if c.key else "rejected"))
    db.add_all(records)
    log(db, "import", f"{len(rows)} rows received" + (f"; held: {batch.note}" if held else ""), import_id=batch.id, new=filename)
    db.flush()
    if not held:
        _process(db, batch, records)
    db.commit()
    return batch


def release_import(db: Session, import_id: str, actor: str, accept: bool):
    lock(db)
    batch = db.get(Import, import_id, with_for_update=True)
    if not batch or batch.status != "held":
        raise UserError("This import is not waiting for a decision.")
    records = list(db.scalars(select(Record).where(Record.import_id == import_id).order_by(Record.row_number)))
    if accept:
        batch.status = "done"
        log(db, "release", "Held import released", actor, import_id=import_id)
        _process(db, batch, records)
    else:
        batch.status = "discarded"
        for r in records:
            r.status = "rejected"
        log(db, "discard", "Held import discarded; no house was touched", actor, import_id=import_id)
    db.commit()


def record_key(record: Record) -> str:
    """The cleaned address always turns back into the same key."""
    data = record.data
    return "|".join([*canonical_address(data["address"]), data["city"].lower(), data["state"]])


def _process(db: Session, batch: Import, records: list[Record]):
    for r in records:
        for i in r.issues:
            log(db, {"fixed": "auto-fix", "flag": "flag", "reject": "reject"}[i["severity"]], i["message"],
                house=r.house, import_id=batch.id, row=r.row_number, field=i["field"], old=i["before"], new=i["after"])

    groups = defaultdict(list)
    for r in records:
        if r.house:
            groups[record_key(r)].append(r)
    store = _Store(db, groups)
    _complete_street_types(db, store, groups, batch.id)
    store.zip_areas = _zip_areas(db, groups)
    touched = []
    for key, incoming in groups.items():
        house = store.follow(key)
        if house and house.id != incoming[0].house:  # a human already merged this spelling into another house
            for r in incoming:
                r.house = house.id
        hid = house.id if house else house_id(key)
        trusted = [house.data] if house and house.status == "active" else []
        waiting = store.open.get(("conflict", hid))
        incoming = _leave_out(db, store, hid, incoming, "rejected", batch.id)
        reasons = _disagreements(house, trusted, incoming)
        if reasons and not waiting:
            incoming = _leave_out(db, store, hid, incoming, "used", batch.id)
            reasons = _disagreements(house, trusted, incoming)
        if not incoming:
            continue
        if reasons or waiting:
            for r in incoming:
                r.status = "review"
            if waiting:
                known = {x["text"] for x in waiting.reasons}
                waiting.reasons = waiting.reasons + [x for x in reasons if x["text"] not in known]
            else:
                db.add(Review(kind="conflict", house=hid, reasons=reasons))
            log(db, "to-review", "; ".join(x["text"] for x in reasons) or "Another record for this house is already waiting",
                house=hid, import_id=batch.id)
            continue
        touched.append(_build(db, store, key, incoming, batch.id))
    _find_near_duplicates(db, store, touched, batch.id)
    _refresh_held(db, store, touched)


def _disagreements(house, trusted, incoming) -> list[dict]:
    reasons = group_conflicts(trusted + [r.data for r in incoming]) if incoming else []
    if trusted and not any(x["field"] == "list_price" for x in reasons):
        reasons += _price_history_reasons(house, incoming)
    return reasons


def _says(record) -> str:
    """What a record claims about the house. Incoming IDs and days listed change every week, so they are not news."""
    facts = [f for f in rules.PHYSICAL_FIELDS + rules.MARKET_FIELDS if f != "days_listed"]
    return repr([record.data.get(f) for f in [*facts, "source", "listed_date"]])


def _leave_out(db, store, hid, incoming, status, import_id) -> list[Record]:
    """Drop records that only repeat one we already settled, so nobody has to answer the same question twice."""
    seen = {_says(r) for r in store.settled(hid, status)}
    fresh = []
    for r in incoming:
        if _says(r) in seen:
            r.status, r.house = status, hid
            log(db, "repeat", "Same as an earlier record a person turned down, so nothing changed" if status == "rejected"
                else "Same as an earlier record that was already settled, so nobody was asked again", house=hid, import_id=import_id, row=r.row_number)
        else:
            fresh.append(r)
    return fresh


def _newest_file_first(db, records, when=None) -> list[Record]:
    """Survivorship keeps the first of equals. A price cut often keeps the old listing date, so the latest file goes first."""
    when = when or dict(db.execute(select(Import.id, Import.created_at)).all())
    order = {k: n for n, k in enumerate(sorted(when, key=when.get, reverse=True))}
    return sorted(records, key=lambda r: (order[r.import_id], r.row_number))


def _complete_street_types(db, store, groups, import_id):
    """Turn '1525 Hickory' into '1525 Hickory Ln' when exactly one such house exists and its details prove it.

    Anything less certain is left alone here, and _find_near_duplicates asks a person.
    """
    active = {h.key: h.data for h in store.houses.values() if h.status == "active"}
    for key in list(groups):
        number, street, unit, *_ = split_key(key)
        if has_street_type(street) or store.follow(key):
            continue
        fits = [k for k in {*groups, *active} if _block(k) == _block(key) and split_key(k)[2] == unit
                and missing_street_type(street, split_key(k)[1])]
        if len(fits) != 1:
            continue
        full = active.get(fits[0]) or groups[fits[0]][0].data
        if not all(same_details(r.data, full) and not conflicts(r.data, full) for r in groups[key]):
            continue
        target = store.follow(fits[0])
        for r in groups.pop(key):
            log(db, "auto-fix", "Street type added: the only match, with the same ZIP, year built and lot size",
                house=target.id if target else house_id(fits[0]), import_id=import_id, row=r.row_number, field="address",
                old=r.data["address"], new=full["address"])
            r.data = {**r.data, "address": full["address"]}
            r.house = house_id(fits[0])
            groups[fits[0]].append(r)


def _price_history_reasons(house, incoming) -> list[dict]:
    """Two things a one-to-one comparison misses: small steps that add up, and a price a person chose."""
    base, chosen = house.data.get("price_base"), house.overrides.get("list_price")
    reasons = []
    for price in sorted({r.data["list_price"] for r in incoming if r.data["list_price"] is not None}):
        if chosen is not None and price != chosen:
            reasons.append({"field": "list_price", "text": f"A person set the price to {money(chosen)}, and a new record says {money(price)}"})
        elif base and difference(base, price) > rules.PRICE_TOLERANCE:
            reasons.append({"field": "list_price", "text": f"Small price changes have added up to {difference(base, price):.0%}: "
                                                           f"{money(base)} at first, now {money(price)}"})
    return reasons


def _zip_areas(db, groups) -> dict:
    """{state: {city: Counter of the first three ZIP digits}}, one vote per house."""
    votes = {k: r[0].data for k, r in groups.items()}
    votes.update({h.key: h.data for h in db.scalars(select(House).where(House.status == "active"))})
    areas = defaultdict(lambda: defaultdict(Counter))
    for data in votes.values():
        if data.get("zip"):
            areas[data["state"]][data["city"]][data["zip"][:3]] += 1
    return areas


def _zip_doubt(areas, data) -> str | None:
    """The ZIP is rare in this city and is the usual one of another city in the state."""
    if not data.get("zip"):
        return None
    cities, area = areas[data["state"]], data["zip"][:3]
    here = cities[data["city"]]
    if here.total() < rules.ZIP_AREA_MIN_HOUSES or here[area] > 0.2 * here.total():
        return None
    for city, there in cities.items():
        if city != data["city"] and there.total() >= rules.ZIP_AREA_MIN_HOUSES and there[area] > 0.5 * there.total():
            return f"ZIP {data['zip']} looks like {city}, not {data['city']}"
    return None


class _Store:
    """Everything already known about the houses in play, loaded in a few queries instead of one per row."""

    def __init__(self, db, keys):
        blocks = {_block(k) for k in keys}
        ids = {house_id(k) for k in keys}
        self.houses = {}
        self.import_times = dict(db.execute(select(Import.id, Import.created_at)).all())
        self.zip_areas = None  # only loaded during an import
        for chunk in _chunks(blocks):
            for h in db.scalars(select(House).where(House.block.in_(chunk))):
                self.houses[h.id] = h
        self.known = {h.id for h in self.houses.values() if h.status == "active"}  # trusted before this change
        ids |= set(self.houses)
        self.used, self.turned_down = defaultdict(list), defaultdict(list)
        self.open, self.near_seen = {}, set()
        for chunk in _chunks(ids):
            for r in db.scalars(select(Record).where(Record.house.in_(chunk), Record.status == "used")):
                self.used[r.house].append(r)
            for r in db.scalars(select(Record).join(Import, Import.id == Record.import_id).where(
                    Record.house.in_(chunk), Record.status == "rejected", Import.status != "discarded")):
                self.turned_down[r.house].append(r)
            for v in db.scalars(select(Review).where(or_(Review.house.in_(chunk), Review.other_house.in_(chunk)))):
                if v.status == "open":
                    self.open[(v.kind, v.house)] = v
                if v.kind == "near":
                    self.near_seen.add(frozenset((v.house, v.other_house)))

    def settled(self, hid, status):
        same = {hid} | {h.id for h in self.houses.values() if h.merged_into == hid}
        return [r for i in same for r in (self.used if status == "used" else self.turned_down)[i]]

    def follow(self, key):
        house = self.houses.get(house_id(key))
        while house and house.merged_into:
            house = self.houses.get(house.merged_into)
        return house


def _chunks(items, size=500):
    items = sorted(items)
    return [items[i:i + size] for i in range(0, len(items), size)]


def _block(key):
    number, _, _, city, state = split_key(key)
    return f"{number}|{city}|{state}"


def _build(db, store, key, incoming, import_id=None, actor=SYSTEM, overrides=None, price_settled=False) -> House:
    """Create or update a golden record from its used records plus the incoming ones.

    price_settled means a person has just looked at the price, so small changes are counted from here again.
    """
    house = store.follow(key)
    hid = house.id if house else house_id(key)
    for r in incoming:
        r.status, r.house = "used", hid
        if r not in store.used[hid]:
            store.used[hid].append(r)
    records = _newest_file_first(db, store.used[hid], store.import_times)
    chosen = overrides or {}
    overrides = {**(house.overrides if house and house.status == "active" else {}), **(overrides or {})}
    golden, why = survivorship([r.data for r in records], overrides)
    golden["id"] = hid
    # The first spelling stays, unless a reviewer confirmed a fuller address.
    golden["address"] = overrides.get("address") or display_address(*split_key(house.key if house else key)[:3])
    before = house.data if house and house.status == "active" else {}
    base = before.get("price_base") or before.get("list_price")
    golden["price_base"] = golden["list_price"] if price_settled or not base else base
    why["address"] = "Fuller or corrected address, confirmed by a person"
    if house is None or house.status != "active":
        if house is None:
            house = House(id=hid, key=key, block=_block(key), data=golden, overrides=overrides, accepted_gaps=[], status="active")
            db.add(house)
            store.houses[hid] = house
        else:
            house.data, house.overrides, house.status = golden, overrides, "active"
        rows = ", ".join(str(r.row_number) for r in records)
        log(db, "merge" if len(records) > 1 else "create",
            f"Combined rows {rows}: same address, no conflicts" if len(records) > 1 and actor == SYSTEM else f"Built from row{'s' if len(records) > 1 else ''} {rows}",
            actor, hid, import_id, new=golden["address"])
        for name, reason in why.items():
            if name == "address":
                continue
            others = sorted({str(r.data[name]) for r in records if r.data.get(name) is not None and r.data[name] != golden[name]})
            log(db, "choose", reason, actor if name in overrides else SYSTEM, hid, import_id, field=name, old=" / ".join(others) or None, new=golden[name])
    else:
        if incoming:
            log(db, "merge", f"Added row {', '.join(str(r.row_number) for r in incoming)}: same address"
                + (", no conflicts" if actor == SYSTEM else ""), actor, hid, import_id)
        for name, value in golden.items():
            if name == "price_base":
                continue
            if house.data.get(name) != value or name in chosen:
                log(db, "update", why.get(name, "Newest accepted value"), actor if name in overrides else SYSTEM, hid, import_id, field=name, old=house.data.get(name), new=value)
        house.data, house.overrides = golden, overrides
    _check_gaps(db, store, house, import_id)
    return house


def _check_gaps(db, store, house, import_id):
    """Open or close the 'price' and 'gap' reviews so they match the current golden values."""
    data = house.data
    doubt = "No usable list price" if data.get("list_price") is None else None
    if not doubt and "list_price" not in house.overrides:
        doubt = suspicious_price(data)
    not_needed = house.accepted_gaps + (rules.LAND_HAS_NO if data.get("property_type") == "Land" else [])
    gaps = [f for f in rules.GAP_FIELDS if data.get(f) is None and f not in not_needed]
    odd_zip = None
    if "zip" not in house.overrides:
        asked = store.open.get(("zip", house.id))
        odd_zip = _zip_doubt(store.zip_areas, data) if store.zip_areas is not None else asked and asked.reasons[0]["text"]
    wanted = {
        "price": [{"field": "list_price", "text": doubt}] if doubt else [],
        "zip": [{"field": "zip", "text": odd_zip}] if odd_zip else [],
        "gap": [{"field": f, "text": f"{LABELS[f]} is missing"} for f in gaps],
    }
    for kind, reasons in wanted.items():
        review = store.open.get((kind, house.id))
        if reasons and review:
            review.reasons = reasons
        elif reasons:
            review = Review(kind=kind, house=house.id, reasons=reasons)
            db.add(review)
            store.open[(kind, house.id)] = review
            log(db, "to-review", "; ".join(r["text"] for r in reasons), house=house.id, import_id=import_id)
        elif review:
            review.status, review.decided_at, review.decided_by = "resolved", now(), SYSTEM
            del store.open[(kind, house.id)]
            log(db, "resolved", f"'{KINDS[kind]}' is no longer an issue", house=house.id, import_id=import_id)


def _find_near_duplicates(db, store, touched, import_id):
    by_block = defaultdict(list)
    for h in store.houses.values():
        if h.status == "active":
            by_block[h.block].append(h)
    for house in touched:
        for other in by_block[house.block]:
            pair = frozenset((house.id, other.id))
            why = is_near_duplicate(house.key, other.key, house.data, other.data) if len(pair) == 2 and pair not in store.near_seen else None
            if why is None:
                continue
            store.near_seen.add(pair)
            # Keep the house we already had, then the better-supported spelling. Only the other one is held,
            # so a typo in a new file can't pull a trusted house out of the export.
            keep, fold = sorted((house, other), key=lambda h: (h.id not in store.known, -len(store.used[h.id]), h.id))
            text_ = f"{why}: {keep.data['address']} or {fold.data['address']}"
            review = Review(kind="near", house=keep.id, other_house=fold.id, reasons=[{"field": "address", "text": text_}])
            db.add(review)
            for h in (keep, fold):
                log(db, "to-review", text_, house=h.id, import_id=import_id)
                if h not in touched:
                    touched.append(h)


def _refresh_held(db, store, houses):
    db.flush()
    ids = {h.id for h in houses}
    blocked = set()
    for chunk in _chunks(ids):
        for v in db.scalars(select(Review).where(Review.status == "open", Review.kind.in_(BLOCKING),
                                                 or_(Review.house.in_(chunk), Review.other_house.in_(chunk)))):
            blocked.add(v.other_house if v.kind == "near" else v.house)
    for h in houses:
        h.held = h.id in blocked


# ------------------------------------------------------------------------------ review
def review_context(db: Session, review: Review) -> dict:
    """Everything the review page needs: the records side by side and the suggested result."""
    house, other = db.get(House, review.house), db.get(House, review.other_house) if review.other_house else None
    records = list(db.scalars(select(Record).where(Record.house == review.house, Record.status == "review")
                              .order_by(Record.row_number))) if review.kind == "conflict" else []
    used, fuller = _used(db, review.house), None
    if review.kind == "near":
        fuller = next((a.data["address"] for a, b in ((house, other), (other, house)) if fuller_address(a.key, b.key)), None)
        columns = [("Record A", house.data), ("Record B", other.data)]
        suggestion, _ = survivorship([r.data for r in _newest_file_first(db, used + _used(db, other.id))], {**other.overrides, **house.overrides})
    elif review.kind == "conflict":
        live = house if house and house.status == "active" else None
        columns = [("What we have now", live.data)] if live else []
        columns += [(r, r.data) for r in records]
        suggestion, _ = survivorship([r.data for r in _newest_file_first(db, (used if live else []) + records)], live.overrides if live else {})
    else:
        columns = [(r, r.data) for r in used]
        suggestion = house.data
    return {"house": house, "other": other, "records": records, "columns": columns, "suggestion": suggestion, "fuller": fuller, "used": used}


def _used(db, hid):
    return list(db.scalars(select(Record).where(Record.house == hid, Record.status == "used").order_by(Record.row_number)))


def read_edits(form: dict, suggestion: dict) -> dict:
    """Values the reviewer changed, checked by the same rules as an import. Untouched fields are ignored."""
    edits, problems = {}, []
    for name in EDITABLE:
        if name not in form:
            continue
        typed = str(form[name]).strip()
        before = suggestion.get(name)
        if typed == ("" if before is None else str(before)):
            continue
        if not typed:
            problems.append(f"{LABELS[name]}: a known value can't be erased. Type the right value instead.")
        elif name in ("property_type", "status"):
            value = find_label(typed, PROPERTY_TYPES if name == "property_type" else STATUSES)
            edits[name] = value
            if value is None:
                problems.append(f"{LABELS[name]}: '{typed}' is not an option.")
        else:
            value, problem = check_zip(typed, suggestion["state"]) if name == "zip" else check_number(name, typed, reviewer=True)
            edits[name] = value
            if problem:
                problems.append(f"{LABELS[name]}: {problem}.")
    if problems:
        raise UserError(" ".join(problems))
    return edits


def decide(db: Session, review_id: str, decision: str, actor: str, form: dict | None = None, use: list[str] | None = None):
    """Apply a human decision. decision is 'approve' or 'reject'; edits in the form make it 'edited'."""
    lock(db)
    review = db.get(Review, review_id, with_for_update=True, populate_existing=True)
    if not review:
        raise UserError("This review doesn't exist.")
    if review.status != "open":
        raise UserError(f"This was already decided by {review.decided_by}.")
    unknown = decision == "unknown" and review.kind == "gap"  # the person doesn't know: keep the house, stop asking
    if unknown:
        decision, form = "approve", {}
    if decision not in ("approve", "reject"):
        raise UserError("Choose approve or reject.")
    context = review_context(db, review)
    edits = read_edits(form or {}, context["suggestion"]) if decision == "approve" else {}
    if review.kind == "near" and decision == "approve" and (form or {}).get("address"):
        if form["address"] not in (context["house"].data["address"], context["other"].data["address"]):
            raise UserError("Pick one of the two addresses.")
        edits["address"] = form["address"]
    if review.kind == "gap" and decision == "approve" and not unknown and not edits:
        raise UserError("Type a value first. If you don't know it, choose I don't know.")
    actor = (actor or "").strip()[:80] or "Reviewer"

    _record_verdict(db, review, context, decision, actor, edits)
    review.status = "rejected" if decision == "reject" else "edited" if edits else "approved"
    review.decided_at, review.decided_by = now(), actor
    db.flush()
    {"conflict": _decide_conflict, "near": _decide_near, "price": _decide_house, "gap": _decide_house, "zip": _decide_house}[review.kind](
        db, review, context, decision, actor, edits, use)
    db.commit()
    return review


def _decide_conflict(db, review, context, decision, actor, edits, use):
    records = context["records"]
    chosen = [r for r in records if decision == "approve" and (use is None or r.id in use)]
    live = context["house"] if context["house"] and context["house"].status == "active" else None
    if decision == "approve" and not chosen and not (live and edits):
        raise UserError("Tick at least one record to use, or choose Reject.")
    for r in records:
        if r not in chosen:
            r.status = "rejected"
            log(db, "reject", "Reviewer chose not to use this record", actor, review.house, r.import_id, r.row_number)
    if decision == "reject":
        return
    log(db, "approve", "Conflict settled: " + "; ".join(x["text"] for x in review.reasons), actor, review.house)
    key = live.key if live else record_key(chosen[0])
    store = _Store(db, [key])
    about_price = any(x["field"] == "list_price" for x in review.reasons) or "list_price" in edits
    if live and about_price and "list_price" in live.overrides and "list_price" not in edits:
        edits["list_price"] = live.overrides["list_price"]  # kept on purpose, so the history says so
    house = _build(db, store, key, chosen, actor=actor, overrides=edits, price_settled=about_price)
    touched = [house]
    _find_near_duplicates(db, store, touched, None)
    _refresh_held(db, store, touched)


def _decide_near(db, review, context, decision, actor, edits, use):
    keep, fold = context["house"], context["other"]
    store = _Store(db, [keep.key, fold.key])
    if decision == "reject":
        for h in (keep, fold):
            log(db, "keep-separate", f"Confirmed as two different houses: {keep.data['address']} and {fold.data['address']}", actor, h.id)
    else:
        moved = store.used.pop(fold.id, [])
        log(db, "approve", f"Same house: {fold.data['address']} merged into {keep.data['address']}", actor, keep.id)
        log(db, "merged-away", f"Merged into {keep.id}", actor, fold.id)
        fold.status, fold.merged_into, fold.held = "merged", keep.id, False
        for r in db.scalars(select(Record).where(Record.house == fold.id, Record.status == "review")):
            r.house = keep.id
        for v in db.scalars(select(Review).where(Review.status == "open", or_(Review.house == fold.id, Review.other_house == fold.id))):
            if v.kind == "conflict" and ("conflict", keep.id) not in store.open:
                v.house = keep.id
            elif v.kind == "conflict":
                target = store.open[("conflict", keep.id)]
                target.reasons = target.reasons + v.reasons
                v.status, v.decided_at, v.decided_by = "resolved", now(), actor
            else:
                v.status, v.decided_at, v.decided_by = "resolved", now(), actor
        if fuller_address(fold.key, keep.key) and "address" not in keep.overrides:
            edits.setdefault("address", fold.data["address"])
            for v in db.scalars(select(Review).where(Review.status == "open", Review.kind == "near", or_(Review.house == keep.id, Review.other_house == keep.id))):
                v.status, v.decided_at, v.decided_by = "resolved", now(), actor  # those asked about the incomplete address
        _build(db, store, keep.key, moved, actor=actor, overrides={**fold.overrides, **keep.overrides, **edits})
    _refresh_held(db, store, [h for h in store.houses.values() if h.status == "active"])


def _decide_house(db, review, context, decision, actor, edits, use):
    house = context["house"]
    store = _Store(db, [house.key])
    if decision == "reject":
        house.status, house.held = "rejected", False
        house.data = {**house.data, "removed_records": [r.id for r in store.used[house.id]]}  # so it can be put back
        for r in store.used[house.id]:
            r.status = "rejected"
        for v in db.scalars(select(Review).where(Review.status == "open", or_(Review.house == house.id, Review.other_house == house.id))):
            if v.kind != "conflict":
                v.status, v.decided_at, v.decided_by = "resolved", now(), actor
        db.flush()
        _refresh_held(db, store, [h for h in store.houses.values() if h.status == "active"])
        log(db, "reject", f"House removed from the clean data ({review.reasons[0]['text']})", actor, house.id)
        return
    if review.kind == "price":
        price = edits.get("list_price", house.data.get("list_price"))
        if price is None:
            raise UserError("Type a list price, or reject the house.")
        edits["list_price"] = price
        log(db, "approve", f"Price confirmed at {price:,}", actor, house.id, field="list_price", new=price)
    elif review.kind == "zip":
        edits.setdefault("zip", house.data["zip"])
        log(db, "approve", f"ZIP confirmed as {edits['zip']}", actor, house.id)
    elif not edits:  # "I don't know". After Save, a second blank is simply asked again
        still = [f for f in rules.GAP_FIELDS if house.data.get(f) is None and f not in edits]
        house.accepted_gaps = sorted({*house.accepted_gaps, *still})
        if still:
            log(db, "approve", "Accepted as unknown: " + ", ".join(LABELS[f] for f in still), actor, house.id)
    _build(db, store, house.key, [], actor=actor, overrides=edits, price_settled="list_price" in edits)
    _refresh_held(db, store, [house])


def restore_house(db: Session, house_id_: str, actor: str):
    """Put a removed house back with the records it had. Anything that was in doubt is asked again."""
    lock(db)
    house = db.get(House, house_id_, with_for_update=True, populate_existing=True)
    if not house or house.status != "rejected":
        raise UserError("This house isn't removed, so there is nothing to put back.")
    actor = (actor or "").strip()[:80] or "Reviewer"
    mine = list(db.scalars(select(Record).where(Record.house == house.id, Record.status == "rejected")))
    if "removed_records" in house.data:
        mine = [r for r in mine if r.id in house.data["removed_records"]]
    else:  # removed before the app kept that list: leave out rows that were turned down one by one
        single = set(db.execute(select(Audit.import_id, Audit.row_number).where(Audit.house == house.id, Audit.action == "reject", Audit.row_number.is_not(None))).all())
        mine = [r for r in mine if (r.import_id, r.row_number) not in single]
    for r in mine:
        r.status = "used"
    db.flush()
    log(db, "restore", "House put back into the clean data", actor, house.id)
    store = _Store(db, [house.key])
    store.zip_areas = _zip_areas(db, {})
    _build(db, store, house.key, [], actor=actor, overrides=dict(house.overrides))
    db.flush()
    active = {h.id for h in store.houses.values() if h.status == "active"}
    for v in db.scalars(select(Review).where(Review.kind == "near", Review.status == "resolved", or_(Review.house == house.id, Review.other_house == house.id))):
        if {v.house, v.other_house} <= active:  # the question was closed only because the house was removed
            v.status, v.decided_at, v.decided_by = "open", None, None
    db.flush()
    _refresh_held(db, store, [h for h in store.houses.values() if h.status == "active"])
    db.commit()
    return house


def accept_all_gaps(db: Session, actor: str) -> int:
    """Mark every open 'missing details' question as unknown, so people can work on the ones that matter."""
    lock(db)
    actor = (actor or "").strip()[:80] or "Reviewer"
    open_ = list(db.scalars(select(Review).where(Review.status == "open", Review.kind == "gap")))
    houses = {}
    for chunk in _chunks({r.house for r in open_}):
        houses.update({h.id: h for h in db.scalars(select(House).where(House.id.in_(chunk)))})
    for review in open_:
        fields, house = [x["field"] for x in review.reasons], houses[review.house]
        house.accepted_gaps = sorted({*house.accepted_gaps, *fields})
        review.status, review.decided_at, review.decided_by = "approved", now(), actor
        log(db, "approve", "Accepted as unknown, together with all other missing details: " + ", ".join(LABELS[f] for f in fields), actor, house.id)
    db.commit()
    return len(open_)


def edit_house(db: Session, house_id_: str, actor: str, form: dict, note: str = ""):
    """A person corrects a settled house. Their values win from now on."""
    lock(db)
    house = db.get(House, house_id_, with_for_update=True, populate_existing=True)
    if not house or house.status != "active":
        raise UserError("This house can't be edited.")
    edits = read_edits(form, house.data)
    if not edits:
        raise UserError("Nothing was changed.")
    actor = (actor or "").strip()[:80] or "Reviewer"
    log(db, "edit", "Edited by hand" + (f": {note.strip()[:300]}" if note.strip() else ""), actor, house.id)
    store = _Store(db, [house.key])
    _build(db, store, house.key, [], actor=actor, overrides=edits, price_settled="list_price" in edits)
    _refresh_held(db, store, [house])
    db.commit()


# ------------------------------------------------------------------------------ outside help
def find_zip(db: Session, review: Review) -> tuple[str, str] | None:
    """Look up a missing or doubtful ZIP. Only runs once the address itself is settled."""
    house = db.get(House, review.house)
    if review.status != "open" or review.kind not in ("gap", "zip"):
        raise UserError("This review isn't about a ZIP.")
    unsettled = db.scalar(select(Review.id).where(Review.status == "open", Review.kind.in_(("near", "conflict")),
                                                  or_(Review.house == house.id, Review.other_house == house.id)))
    if unsettled:
        raise UserError("Settle the address first: this house still has an open question about its records.")
    street = house.data["address"].split(" Unit ")[0]
    found = outside.lookup_zip(street, house.data["city"], house.data["state"])
    return found if found and check_zip(found[0], house.data["state"])[0] else None


def _shown(name, value):
    if value is None:
        return "unknown"
    return money(value) if name in ("list_price", "arv_estimate", "repair_estimate", "rent_estimate_monthly") else str(value)


def _ai_question(db, review) -> tuple[str, dict[str, str]] | None:
    """The question for the AI and its possible answers in words, or None when AI could only guess."""
    context = review_context(db, review)
    house, other = context["house"], context["other"]
    focus = list(dict.fromkeys(x["field"] for x in review.reasons))
    describe = lambda data: ", ".join(f"{LABELS[f]} {_shown(f, data.get(f))}" for f in ["address", *EDITABLE])
    lines = ["Why this was flagged: " + "; ".join(x["text"] for x in review.reasons)]
    options = {}
    if review.kind == "conflict":
        for letter, (record, data) in zip("ABCDEFGHIJ", context["columns"]):
            name = record if isinstance(record, str) else f"{data['source']}, row {record.row_number}, listed {data['listed_date'] or 'unknown'}"
            lines.append(f"Option {letter} ({name}): {describe(data)}")
            options[letter] = ", ".join(f"{LABELS[f]} {_shown(f, data.get(f))}" for f in focus) + f" ({name.split(',')[0]})"
    elif review.kind == "near":
        lines += [f"First address: {describe(house.data)}", f"Second address: {describe(other.data)}"]
        options = {"same": "They are the same house", "different": "They are two different houses"}
    elif review.kind == "price" and house.data.get("list_price") is not None:
        lines.append(f"The house: {describe(house.data)}")
        options = {"right": f"{money(house.data['list_price'])} is probably right", "wrong": f"{money(house.data['list_price'])} is probably a mistake"}
    else:
        return None  # nothing to weigh: the AI can't know a missing price or detail
    behind = [("first" if review.kind == "near" else "trusted", r) for r in _used(db, review.house)]
    behind += [("second", r) for r in _used(db, other.id)] if other else []
    for group, r in behind[:20]:
        lines.append(f"Record behind the {group} house: {r.data['source']}, listed {r.data['listed_date'] or 'unknown'}: {describe(r.data)}")
    return "\n".join(lines), options


def can_suggest(db: Session, review: Review) -> bool:
    return outside.ai_enabled() and review.status == "open" and _ai_question(db, review) is not None


def suggestion_for(db: Session, review: Review) -> Suggestion | None:
    """The saved suggestion, unless the records have changed since it was made."""
    asked = _ai_question(db, review)
    if not asked:
        return None
    digest = hashlib.sha256(asked[0].encode()).hexdigest()
    return db.scalar(select(Suggestion).where(Suggestion.review_id == review.id, Suggestion.question_hash == digest)
                     .order_by(Suggestion.created_at.desc()).limit(1))


def advice_for(db: Session, reviews: list[Review]) -> tuple[dict[str, Suggestion], list[str]]:
    """For a page of questions: the suggestions we have, and the questions the AI could still look at."""
    if not outside.ai_enabled():
        return {}, []
    asked = set(db.scalars(select(Suggestion.review_id).where(Suggestion.review_id.in_([r.id for r in reviews]))))
    priced = {h.id for h in db.scalars(select(House).where(House.id.in_([r.house for r in reviews if r.kind == "price"])))
              if h.data.get("list_price") is not None}
    saved, open_ = {}, []
    for r in reviews:
        if r.kind in ("conflict", "near") or (r.kind == "price" and r.house in priced):
            found = suggestion_for(db, r) if r.id in asked else None
            if found:
                saved[r.id] = found
            else:
                open_.append(r.id)
    return saved, open_


def suggest(db: Session, review_id: str) -> Suggestion:
    """Ask the AI once per question. It never changes a record."""
    review = db.get(Review, review_id)
    if not review or not can_suggest(db, review):
        raise UserError("There is no AI suggestion for this.")
    saved = suggestion_for(db, review)
    if saved:
        return saved
    today = db.scalar(select(func.count(Suggestion.id)).where(Suggestion.created_at > now() - timedelta(days=1)))
    if today >= rules.AI_DAILY_LIMIT:
        raise UserError("The AI has reached its daily limit. You can decide without it.")
    question, options = _ai_question(db, review)
    option, reason = outside.ask_ai(question, options)
    saved = Suggestion(review_id=review.id, question_hash=hashlib.sha256(question.encode()).hexdigest(), option=option,
                       label=options.get(option, "Not sure"), reason=reason)
    db.add(saved)
    log(db, "suggest", f"AI suggested: {saved.label}. {reason}", "AI", review.house)
    db.commit()
    return saved


def in_short(saved: Suggestion) -> str:
    return "AI isn't sure about this one" if saved.option == "not_sure" else f"AI suggests: {saved.label}"


def _record_verdict(db, review, context, decision, actor, edits):
    """Remember whether the person agreed with the AI, so its advice can be judged over time."""
    saved = suggestion_for(db, review)
    if not saved or saved.option == "not_sure":
        return
    if review.kind == "conflict":
        final = {**context["suggestion"], **edits}
        _, data = context["columns"]["ABCDEFGHIJ".index(saved.option)]
        kept = context["house"].data if decision == "reject" and context["house"] else final
        saved.followed = all(kept.get(x["field"]) == data.get(x["field"]) for x in review.reasons)
    elif review.kind == "near":
        saved.followed = (saved.option == "same") == (decision == "approve")
    else:
        same_price = edits.get("list_price", context["house"].data["list_price"]) == context["house"].data["list_price"]
        saved.followed = (saved.option == "right") == (decision == "approve" and same_price)
    log(db, "verdict", f"The decision {'agreed' if saved.followed else 'disagreed'} with the AI suggestion", actor, review.house)


def ai_record(db: Session) -> tuple[int, int]:
    """(suggestions people agreed with, suggestions decided on)"""
    decided = list(db.scalars(select(Suggestion.followed).where(Suggestion.followed.is_not(None))))
    return sum(decided), len(decided)


# ------------------------------------------------------------------------------ reporting
def raised_by(db: Session, batch: Import):
    """A filter for the questions this file raised, so its report isn't mixed up with older ones."""
    released = db.scalar(select(Audit.at).where(Audit.import_id == batch.id, Audit.action == "release"))
    start = released or batch.created_at
    end = db.scalar(select(func.min(Import.created_at)).where(Import.created_at > start))
    raised = [Review.created_at >= start] + ([Review.created_at < end] if end else [])
    joined = select(Record.house).where(Record.import_id == batch.id, Record.status == "review")  # added to an older question
    return or_(and_(*raised), and_(Review.kind == "conflict", Review.house.in_(joined)))


def blanks(records: list[Record], field: str) -> list[tuple[str, str]]:
    """Why each record has nothing usable in this field: (what the file said, why we left it out)."""
    found = []
    for r in records:
        if r.data.get(field) is None:
            said = str(r.raw.get(field) or "").strip()
            note = next((i["message"] for i in r.issues if i["field"] == field and i["severity"] != "fixed"), "")
            found.append((said, note if said else ""))
    return list(dict.fromkeys(found))


def import_report(db: Session, batch: Import) -> dict:
    records = list(db.scalars(select(Record).where(Record.import_id == batch.id).order_by(Record.row_number)))
    ids = {r.house for r in records if r.house}
    houses = {}
    for chunk in _chunks(ids):
        houses.update({h.id: h for h in db.scalars(select(House).where(House.id.in_(chunk)))})
    problems = defaultdict(Counter)
    for r in records:
        house = houses.get(r.house)
        for i in r.issues:
            line = problems[i["type"]]
            line["found"] += 1
            line[_outcome(r, i, house)] += 1
    live = [h for h in houses.values() if h.status == "active"]
    used = [r for r in records if r.status == "used"]
    earlier = set()  # houses that already had a record before this file
    for chunk in _chunks({r.house for r in used}):
        earlier |= set(db.scalars(select(Record.house).join(Import, Import.id == Record.import_id).where(
            Record.house.in_(chunk), Record.status == "used", Import.created_at < batch.created_at)))
    # Different addresses that share year built and exact lot size: probably copied specs. Never merged, only reported.
    twins = defaultdict(set)
    for r in used:
        if r.data.get("year_built") and r.data.get("lot_sqft"):
            twins[(r.data["year_built"], r.data["lot_sqft"])].add(r.house)
    order = {"reject": 0, "flag": 1, "fixed": 2}
    severity = {i["type"]: i["severity"] for r in records for i in r.issues}
    return {
        "records": records,
        "problems": sorted(((ISSUE_LABELS.get(t, t), severity[t], c) for t, c in problems.items()),
                           key=lambda x: (order[x[1]], -x[2]["found"])),
        "houses": len(live), "duplicates": len(used) - len({r.house for r in used} - earlier),
        "held": sum(h.held for h in live), "ready": sum(not h.held for h in live),
        "in_review": sum(r.status == "review" for r in records),
        "rejected": [r for r in records if r.status == "rejected"],
        "touched": sum(any(i["severity"] == "fixed" for i in r.issues) for r in records),
        "fixes": sum(i["severity"] == "fixed" for r in records for i in r.issues),
        "flags": sum(i["severity"] == "flag" for r in records for i in r.issues),
        "questions": Counter(db.scalars(select(Review.kind).where(Review.status == "open", raised_by(db, batch)))),
        "copied_specs": sum(len(v) for v in twins.values() if len(v) > 1),
    }


def _outcome(record, issue, house) -> str:
    if issue["severity"] == "fixed":
        return "auto"
    if issue["severity"] == "reject":
        return "ignored"  # the rules left this row out; no person was involved
    if record.status == "rejected":
        return "removed"
    if record.status in ("review", "waiting") or not house:
        return "open"
    name = issue["field"]
    if name == "source" or name == "listed_date":
        return "ignored"  # it only lowers this row's rank when values are compared
    if name in house.overrides:
        return "human"
    if house.data.get(name) is not None:
        return "filled"
    return "human" if name in house.accepted_gaps else "open" if name in rules.GAP_FIELDS + ["list_price"] else "ignored"


def price_changes(db: Session, limit: int = 15) -> list[dict]:
    """Price changes the app accepted by itself, newest first. Nothing is asked, but nothing is hidden."""
    found = db.execute(select(Audit, House.data).join(House, House.id == Audit.house).where(
        Audit.actor == SYSTEM, Audit.action == "update", Audit.field == "list_price", Audit.old.is_not(None), Audit.new.is_not(None))
        .order_by(Audit.id.desc()).limit(limit)).all()
    return [{"house": a.house, "address": f"{d['address']}, {d['city']}", "old": float(a.old), "new": float(a.new),
             "change": float(a.new) / float(a.old) - 1, "at": a.at} for a, d in found]


def source_trend(db: Session) -> list[dict]:
    """Score per source, newest import against the one before it that had the same source."""
    history = defaultdict(list)
    for batch in db.scalars(select(Import).where(Import.status != "discarded").order_by(Import.created_at)):
        for source, s in batch.source_scores.items():
            history[source].append({"score": 100 * s["good"] / s["rows"], "rows": s["rows"], "import": batch.filename})
    result = [{"source": s, "now": h[-1], "change": h[-1]["score"] - h[-2]["score"] if len(h) > 1 else None,
               "too_few": len(h) > 1 and min(h[-1]["rows"], h[-2]["rows"]) < rules.MIN_ROWS_FOR_TREND,
               "history": h[-12:]} for s, h in history.items()]
    return sorted(result, key=lambda x: x["now"]["score"])


def _safe_cell(value):
    """Stop a spreadsheet from running a cell that starts like a formula."""
    return "'" + value if isinstance(value, str) and value[:1] in "=+-@\t\r" and value[:1] else value


def export_csv(db: Session) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(rules.EXPORT_COLUMNS)
    houses = db.scalars(select(House).where(House.status == "active", House.held.is_(False)))
    for h in sorted(houses, key=lambda h: (h.data["state"], h.data["city"], h.data["address"])):
        writer.writerow([_safe_cell(h.data.get(c)) for c in rules.EXPORT_COLUMNS])
    return out.getvalue()


def history(db: Session, house: House) -> list[Audit]:
    ids = {house.id} | set(db.scalars(select(House.id).where(House.merged_into == house.id)))
    return list(db.scalars(select(Audit).where(Audit.house.in_(ids)).order_by(Audit.id)))


def reset(db: Session):
    lock(db)
    for table in (Audit, Suggestion, Review, House, Record, Import):
        db.query(table).delete()
    db.commit()
