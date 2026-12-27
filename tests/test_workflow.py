import csv
import io

import pytest
from conftest import ROOT, TODAY
from sqlalchemy import func, select

from cleaner import service
from cleaner.models import Audit, House, Import, Record, Review
from cleaner.rules import EXPORT_COLUMNS

TYPO = {"address": "1525 Hickry Ln"}


def houses(db, status="active"):
    return list(db.scalars(select(House).where(House.status == status)))


def reviews(db, kind=None):
    return [r for r in db.scalars(select(Review).where(Review.status == "open")) if kind in (None, r.kind)]


def exported(db):
    return list(csv.DictReader(io.StringIO(service.export_csv(db))))


def test_challenge_file(db):
    batch = service.import_file(db, "m.csv", (ROOT / "samples/messy-properties.csv").read_bytes(), TODAY)
    report = service.import_report(db, batch)
    assert (batch.rows, report["houses"], report["duplicates"], report["held"]) == (187, 120, 67, 5)
    rows = exported(db)
    assert len(rows) == 115 and list(rows[0]) == EXPORT_COLUMNS
    assert {r["city"] for r in rows} == {"Atlanta", "Dallas", "Fort Worth", "Houston", "Indianapolis", "Kansas City", "Memphis"}
    assert all(10_000 <= float(r["list_price"]) <= 5_000_000 for r in rows)
    assert len({r["id"] for r in rows}) == 115
    for _, _, c in report["problems"]:  # every problem found is accounted for exactly once
        assert c["found"] == sum(v for k, v in c.items() if k != "found")


def test_result_agrees_with_the_clean_reference(db):
    """Every value we publish for a house in their clean file must match it, apart from small market updates."""
    service.import_file(db, "m.csv", (ROOT / "samples/messy-properties.csv").read_bytes(), TODAY)
    ours = {(r["address"], r["city"]): r for r in exported(db)}
    checked = 0
    for truth in csv.DictReader(open(ROOT / "tests/clean-reference.csv")):
        row = ours.get((truth["address"], truth["city"]))
        for name in ("state", "zip", "property_type", "beds", "baths", "sqft", "year_built", "lot_sqft", "arv_estimate") if row else ():
            if row[name]:
                assert row[name] == truth[name] or float(row[name]) == float(truth[name]), (truth["address"], name)
                checked += 1
        if row:
            assert abs(float(row["list_price"]) / float(truth["list_price"]) - 1) <= .15
    assert checked > 200


def test_shared_id_does_not_merge_houses(db):
    content = b"id,address,city,state,list_price,source\nP1,1 Oak St,Dallas,TX,100000,LEGACY\nP1,2 Elm St,Dallas,TX,100000,LEGACY"
    service.import_file(db, "x.csv", content, TODAY)
    assert len(houses(db)) == 2


def test_same_file_twice_changes_nothing(db, load):
    load({})
    before = db.scalar(select(func.count(Audit.id)))
    with pytest.raises(service.AlreadyImported):
        load({})
    db.rollback()
    assert db.scalar(select(func.count(Audit.id))) == before


def test_conflict_never_overwrites_a_trusted_house(db, load):
    load({})
    load({"list_price": "240000", "source": "agent spreadsheet", "listed_date": "2026-12-01"})
    assert exported(db)[0]["list_price"] == "156000"
    [review] = reviews(db, "conflict")
    service.decide(db, review.id, "approve", "Priya", {"list_price": "240000"})
    assert exported(db)[0]["list_price"] == "240000"
    assert any(a.actor == "Priya" for a in service.history(db, houses(db)[0]))


def test_conflict_reject_keeps_old_values(db, load):
    load({})
    load({"beds": "4"})
    service.decide(db, reviews(db)[0].id, "reject", "Priya")
    assert exported(db)[0]["beds"] == "2" and not reviews(db)


def test_choosing_the_old_value_is_still_recorded(db, load):
    load({"source": "agent spreadsheet"})
    load({"list_price": "240000", "listed_date": "2026-12-01"})
    service.decide(db, reviews(db)[0].id, "approve", "Priya", {"list_price": "156000"})
    house = houses(db)[0]
    assert (house.data["list_price"], house.data["source"]) == (156000, "Agent Listing")
    assert any(a.actor == "Priya" and a.field == "list_price" and a.new == "156000" for a in service.history(db, house))


@pytest.mark.parametrize("typed", [None, "156000", "240000", "199000"])
def test_what_the_page_shows_is_what_gets_saved(db, load, typed):
    load({}, {"list_price": "240000"})
    assert exported(db) == []
    [review] = reviews(db)
    shown = service.review_context(db, review)["suggestion"]
    form = {f: "" if shown[f] is None else str(shown[f]) for f in service.EDITABLE} | ({"list_price": typed} if typed else {})
    service.decide(db, review.id, "approve", "", form)
    assert {f: exported(db)[0][f] for f in ("list_price", "beds", "sqft")} == {f: form[f] for f in ("list_price", "beds", "sqft")}
    assert typed or houses(db)[0].overrides == {}  # leaving the suggestion alone must not pin it


def test_third_record_joins_the_open_conflict(db, load):
    load({}, {"list_price": "240000"})
    load({"list_price": "158000", "listed_date": "2026-12-02"})
    assert len(reviews(db)) == 1
    assert len(service.review_context(db, reviews(db)[0])["records"]) == 3


def test_near_duplicate_holds_only_the_newcomer_then_merges(db, load):
    load({})
    load({**TYPO, "beds": "", "list_price": "155000", "listed_date": "2026-12-02"})
    assert [r["address"] for r in exported(db)] == ["1525 Hickory Ln"]
    [review] = reviews(db, "near")
    service.decide(db, review.id, "approve", "Priya")
    [row] = exported(db)
    assert (row["address"], row["list_price"]) == ("1525 Hickory Ln", "155000")
    # The misspelling is remembered: next time it goes straight to the right house.
    load({**TYPO, "list_price": "154000", "listed_date": "2026-12-05"})
    assert exported(db)[0]["list_price"] == "154000" and not reviews(db)


def test_near_duplicate_kept_separate_is_not_asked_again(db, load):
    load({}, TYPO)
    service.decide(db, reviews(db, "near")[0].id, "reject", "Priya")
    assert len(exported(db)) == 2
    load({**TYPO, "listed_date": "2026-12-05"})
    assert not reviews(db)


def test_missing_price_is_held_until_someone_types_one(db, load):
    load({"list_price": "$12"}, *[{"address": f"{n} Elm St"} for n in range(1, 5)])
    assert len(exported(db)) == 4
    [review] = reviews(db, "price")
    for bad in ({"list_price": ""}, {"list_price": "12"}, {"list_price": "abc"}):
        with pytest.raises(service.UserError):
            service.decide(db, review.id, "approve", "", bad)
        db.rollback()
    service.decide(db, review.id, "approve", "", {"list_price": "$160,000"})
    assert len(exported(db)) == 5
    assert db.get(Review, review.id).status == "edited"


def test_suspicious_price_can_be_confirmed(db, load):
    load({"list_price": "18500"})
    assert exported(db) == []
    service.decide(db, reviews(db, "price")[0].id, "approve", "", {"list_price": "18500"})
    assert exported(db)[0]["list_price"] == "18500" and not reviews(db)


def test_later_file_fills_a_missing_price_and_closes_the_review(db, load):
    load({"list_price": ""}, *[{"address": f"{n} Elm St"} for n in range(1, 5)])
    load({"listed_date": "2026-12-01"})
    assert not reviews(db) and len(exported(db)) == 5


def test_gap_is_exported_blank_and_can_be_accepted(db, load):
    load({"beds": "", "zip": "761"})
    assert exported(db)[0]["zip"] == ""
    service.decide(db, reviews(db, "gap")[0].id, "approve", "", {"beds": "3", "zip": ""})
    assert exported(db)[0]["beds"] == "3"
    [left] = reviews(db, "gap")  # Save keeps what was typed and still asks about the rest
    assert [x["field"] for x in left.reasons] == ["zip"]
    with pytest.raises(service.UserError, match="I don't know"):
        service.decide(db, left.id, "approve", "", {"zip": ""})
    db.rollback()
    service.decide(db, left.id, "unknown", "")
    assert not reviews(db) and exported(db)[0]["zip"] == ""
    load({"beds": "", "zip": "", "listed_date": "2026-12-01"})
    assert not reviews(db)


def test_removed_house_leaves_the_export(db, load):
    load({"beds": ""})
    service.decide(db, reviews(db)[0].id, "reject", "")
    assert exported(db) == []


def test_a_decision_counts_once(db, load):
    load({"beds": ""})
    rid = reviews(db)[0].id
    service.decide(db, rid, "unknown", "Priya")
    with pytest.raises(service.UserError, match="already decided by Priya"):
        service.decide(db, rid, "reject", "Daniel")


def test_bad_file_is_held_and_can_be_discarded(db, load):
    load({})
    batch = load({"list_price": "12", "listed_date": "2026-12-01"}, {"address": "nowhere"}, {"address": "9 Elm St"})
    assert batch.status == "held" and len(houses(db)) == 1
    service.release_import(db, batch.id, "Priya", accept=False)
    assert len(houses(db)) == 1 and db.get(Import, batch.id).status == "discarded"


def test_held_file_can_be_released(db, load):
    batch = load({"address": "nowhere"}, {})
    service.release_import(db, batch.id, "Priya", accept=True)
    assert len(exported(db)) == 1


def test_raw_rows_are_kept_as_received(db, load):
    load({"address": " 1525 HICKORY LANE ", "list_price": "$156,000.0"})
    raw = db.scalar(select(Record)).raw
    assert raw["address"] == " 1525 HICKORY LANE " and raw["list_price"] == "$156,000.0"


def test_export_cannot_run_formulas(db):
    assert service._safe_cell("=HYPERLINK(1)") == "'=HYPERLINK(1)" and service._safe_cell(-5) == -5


def test_rows_left_out_by_the_rules_are_not_credited_to_a_person(db, load):
    batch = load({"address": "nowhere"}, *[{"address": f"{n} Elm St"} for n in range(1, 5)])
    [(label, _, counts)] = service.import_report(db, batch)["problems"]
    assert label == "No usable address"
    assert (counts["ignored"], counts["human"] + counts["removed"]) == (1, 0)


def test_reviewer_can_enter_a_price_the_import_rejected(db, load):
    load({"list_price": "6000000", "arv_estimate": ""}, *[{"address": f"{n} Elm St"} for n in range(1, 5)])
    [review] = reviews(db, "price")
    service.decide(db, review.id, "approve", "Simran", {"list_price": "6000000"})
    assert "6000000" in {r["list_price"] for r in exported(db)}
    # A later file with the same unsupported price doesn't undo the decision.
    load({"list_price": "6000000", "arv_estimate": "", "listed_date": "2026-12-01"})
    assert "6000000" in {r["list_price"] for r in exported(db)} and not reviews(db, "price")
