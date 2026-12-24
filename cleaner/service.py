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
from datetime import date

from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from . import rules
from .clean import (ISSUE_LABELS, PROPERTY_TYPES, STATUSES, canonical_address, check_number, check_zip, clean_rows,
                    display_address, read_csv, split_key)
from .match import LABELS, group_conflicts, is_near_duplicate, survivorship, suspicious_price
from .models import Audit, House, Import, Record, Review, house_id, now

SYSTEM = "System"
KINDS = {"conflict": "Records disagree", "near": "Possible same house", "price": "Price needed", "gap": "Missing details"}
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
    touched = []
    for key, incoming in groups.items():
        house = store.follow(key)
        if house and house.id != incoming[0].house:  # a human already merged this spelling into another house
            for r in incoming:
                r.house = house.id
        hid = house.id if house else house_id(key)
        trusted = [house.data] if house and house.status == "active" else []
        waiting = store.open.get(("conflict", hid))
        reasons = group_conflicts(trusted + [r.data for r in incoming])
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


class _Store:
    """Everything already known about the houses in play, loaded in a few queries instead of one per row."""

    def __init__(self, db, keys):
        blocks = {_block(k) for k in keys}
        ids = {house_id(k) for k in keys}
        self.houses = {}
        for chunk in _chunks(blocks):
            for h in db.scalars(select(House).where(House.block.in_(chunk))):
                self.houses[h.id] = h
        self.known = {h.id for h in self.houses.values() if h.status == "active"}  # trusted before this change
        ids |= set(self.houses)
        self.used = defaultdict(list)
        self.open, self.near_seen = {}, set()
        for chunk in _chunks(ids):
            for r in db.scalars(select(Record).where(Record.house.in_(chunk), Record.status == "used")):
                self.used[r.house].append(r)
            for v in db.scalars(select(Review).where(or_(Review.house.in_(chunk), Review.other_house.in_(chunk)))):
                if v.status == "open":
                    self.open[(v.kind, v.house)] = v
                if v.kind == "near":
                    self.near_seen.add(frozenset((v.house, v.other_house)))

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


def _build(db, store, key, incoming, import_id=None, actor=SYSTEM, overrides=None) -> House:
    """Create or update a golden record from its used records plus the incoming ones."""
    house = store.follow(key)
    hid = house.id if house else house_id(key)
    for r in incoming:
        r.status, r.house = "used", hid
        if r not in store.used[hid]:
            store.used[hid].append(r)
    records = store.used[hid]
    chosen = overrides or {}
    overrides = {**(house.overrides if house and house.status == "active" else {}), **(overrides or {})}
    golden, why = survivorship([r.data for r in records], overrides)
    golden["id"] = hid
    golden["address"] = display_address(*split_key(house.key if house else key)[:3])  # the reviewer's choice of spelling stays
    why.pop("address", None)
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
            others = sorted({str(r.data[name]) for r in records if r.data.get(name) is not None and r.data[name] != golden[name]})
            log(db, "choose", reason, actor if name in overrides else SYSTEM, hid, import_id, field=name, old=" / ".join(others) or None, new=golden[name])
    else:
        if incoming:
            log(db, "merge", f"Added row {', '.join(str(r.row_number) for r in incoming)}: same address"
                + (", no conflicts" if actor == SYSTEM else ""), actor, hid, import_id)
        for name, value in golden.items():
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
    gaps = [f for f in rules.GAP_FIELDS if data.get(f) is None and f not in house.accepted_gaps]
    wanted = {
        "price": [{"field": "list_price", "text": doubt}] if doubt else [],
        "gap": [{"field": f, "text": f"{LABELS[f]}: no record has a usable value"} for f in gaps],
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
            score = is_near_duplicate(house.key, other.key) if len(pair) == 2 and pair not in store.near_seen else None
            if score is None:
                continue
            store.near_seen.add(pair)
            # Keep the house we already had, then the better-supported spelling. Only the other one is held,
            # so a typo in a new file can't pull a trusted house out of the export.
            keep, fold = sorted((house, other), key=lambda h: (h.id not in store.known, -len(store.used[h.id]), h.id))
            text_ = f"Street names are {score:.0f}% similar: {keep.data['address']} or {fold.data['address']}"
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
    used = _used(db, review.house)
    if review.kind == "near":
        columns = [("Record A", house.data), ("Record B", other.data)]
        suggestion, _ = survivorship([r.data for r in used + _used(db, other.id)], {**other.overrides, **house.overrides})
    elif review.kind == "conflict":
        live = house if house and house.status == "active" else None
        columns = [("Trusted now", live.data)] if live else []
        columns += [(r, r.data) for r in records]
        suggestion, _ = survivorship([r.data for r in (used if live else []) + records], live.overrides if live else {})
    else:
        columns = [(r, r.data) for r in used]
        suggestion = house.data
    return {"house": house, "other": other, "records": records, "columns": columns, "suggestion": suggestion}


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
            value = (PROPERTY_TYPES if name == "property_type" else STATUSES).get(typed.lower())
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
    if decision not in ("approve", "reject"):
        raise UserError("Choose approve or reject.")
    context = review_context(db, review)
    edits = read_edits(form or {}, context["suggestion"]) if decision == "approve" else {}
    actor = (actor or "").strip()[:80] or "Reviewer"

    review.status = "rejected" if decision == "reject" else "edited" if edits else "approved"
    review.decided_at, review.decided_by = now(), actor
    db.flush()
    {"conflict": _decide_conflict, "near": _decide_near, "price": _decide_house, "gap": _decide_house}[review.kind](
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
    house = _build(db, store, key, chosen, actor=actor, overrides=edits)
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
        _build(db, store, keep.key, moved, actor=actor, overrides={**fold.overrides, **keep.overrides, **edits})
    _refresh_held(db, store, [h for h in store.houses.values() if h.status == "active"])


def _decide_house(db, review, context, decision, actor, edits, use):
    house = context["house"]
    store = _Store(db, [house.key])
    if decision == "reject":
        house.status, house.held = "rejected", False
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
    else:
        still = [f for f in rules.GAP_FIELDS if house.data.get(f) is None and f not in edits]
        house.accepted_gaps = sorted({*house.accepted_gaps, *still})
        if still:
            log(db, "approve", "Accepted as unknown: " + ", ".join(LABELS[f] for f in still), actor, house.id)
    _build(db, store, house.key, [], actor=actor, overrides=edits)
    _refresh_held(db, store, [house])


# ------------------------------------------------------------------------------ reporting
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
    for table in (Audit, Review, House, Record, Import):
        db.query(table).delete()
    db.commit()
