"""Rules added after going through every rule with real listings in mind."""
import pytest
from conftest import to_csv
from sqlalchemy import select
from test_workflow import exported, houses, reviews

from cleaner import outside, rules, service
from cleaner.models import Audit, Review, Suggestion

NO_TYPE = {"address": "1525 Hickory"}


# --- half-written addresses
@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_street_type_is_added_when_the_details_prove_it(db, load, order):
    rows = [{}, {**NO_TYPE, "list_price": "155000"}]
    load(*[rows[i] for i in order])
    [row] = exported(db)
    assert row["address"] == "1525 Hickory Ln" and not reviews(db)
    assert any("Street type added" in a.reason for a in service.history(db, houses(db)[0]))


def test_street_type_joins_a_house_we_already_have(db, load):
    load({})
    load({**NO_TYPE, "listed_date": "2026-12-01", "list_price": "150000"})
    assert [r["list_price"] for r in exported(db)] == ["150000"]


def test_street_type_is_asked_about_when_unsure(db, load):
    load({}, {**NO_TYPE, "zip": ""})
    assert len(reviews(db, "near")) == 1
    service.reset(db)
    load({}, {"address": "1525 Hickory Ct", "year_built": "1950"}, NO_TYPE)  # two streets fit
    assert len(reviews(db, "near")) == 2


def test_street_type_unknown_stays_as_it_is(db, load):
    load(NO_TYPE)
    assert exported(db)[0]["address"] == "1525 Hickory" and not reviews(db)


def test_missing_unit_goes_to_a_person_and_the_fuller_address_wins(db, load):
    load({"address": "5 Oak St"})
    load({"address": "5 Oak St Unit 2", "listed_date": "2026-12-01"}, {"address": "5 Oak St Unit 3", "listed_date": "2026-12-01"})
    assert [r["address"] for r in exported(db)] == ["5 Oak St"]
    pick = next(r for r in reviews(db, "near") if "Unit 2" in r.reasons[0]["text"])
    service.decide(db, pick.id, "approve", "Simran")
    assert not reviews(db)  # the question about Unit 3 was about the incomplete address
    assert sorted(r["address"] for r in exported(db)) == ["5 Oak St Unit 2", "5 Oak St Unit 3"]
    load({"address": "5 Oak St Unit 2", "listed_date": "2026-12-05", "list_price": "155000"})
    assert len(exported(db)) == 2


# --- prices
def test_small_price_changes_add_up(db, load):
    for month, price in ((1, 156000), (2, 165000), (3, 174000)):
        load({"list_price": str(price), "listed_date": f"2026-0{month}-01"})
    assert exported(db)[0]["list_price"] == "174000" and not reviews(db)
    assert len(service.price_changes(db)) == 2  # accepted, but listed
    load({"list_price": "183000", "listed_date": "2026-04-01"})  # 5% more, but 17% in total
    [review] = reviews(db, "conflict")
    assert "added up to 17%" in review.reasons[0]["text"]
    service.decide(db, review.id, "approve", "Simran", {"list_price": "183000"})
    assert exported(db)[0]["list_price"] == "183000" and houses(db)[0].data["price_base"] == 183000


def test_a_price_set_by_a_person_is_never_ignored_or_overwritten(db, load):
    load({})
    service.edit_house(db, houses(db)[0].id, "Simran", {"list_price": "160000"})
    load({"list_price": "157000", "listed_date": "2026-12-01"})
    assert exported(db)[0]["list_price"] == "160000"
    [review] = reviews(db, "conflict")
    service.decide(db, review.id, "approve", "Simran", {"list_price": "157000"})
    assert exported(db)[0]["list_price"] == "157000"


# --- ZIP belongs to another city
def two_cities():
    return [{"address": f"{n} Elm St", "zip": "76114"} for n in range(1, 16)] + \
           [{"address": f"{n} Pine St", "city": "Houston", "zip": "77002"} for n in range(1, 7)]


def test_zip_of_another_city_is_questioned_but_still_exported(db, load):
    load(*two_cities(), {"address": "9 Oak St", "zip": "77002"})
    [review] = reviews(db, "zip")
    assert "looks like Houston, not Fort Worth" in review.reasons[0]["text"] and len(exported(db)) == 22
    service.decide(db, review.id, "approve", "Simran", {"zip": "76115"})
    assert "76115" in {r["zip"] for r in exported(db)} and not reviews(db)


def test_confirmed_or_unproven_zip_is_not_asked_about(db, load):
    load({"address": "9 Oak St", "zip": "77002"}, {"address": "1 Pine St", "city": "Houston", "zip": "77002"})
    assert not reviews(db)  # too few houses to know what is normal
    load(*two_cities())
    load({"address": "11 Oak St", "zip": "77002"})
    service.decide(db, reviews(db, "zip")[-1].id, "approve", "Simran", {})
    load({"address": "11 Oak St", "zip": "77002", "listed_date": "2026-12-01"})
    assert all(r.status != "open" for r in db.scalars(select(Review).where(Review.house == houses(db)[-1].id)))


# --- people
def test_accept_all_gaps_leaves_real_questions(db, load):
    load({"beds": ""}, {"address": "2 Elm St", "zip": ""}, {"address": "3 Elm St", "list_price": "18500"})
    assert service.accept_all_gaps(db, "Simran") == 2
    assert [r.kind for r in reviews(db)] == ["price"]
    load({"beds": "", "listed_date": "2026-12-01"})
    assert len(reviews(db)) == 1


def test_edit_a_settled_house(db, load):
    load({})
    hid = houses(db)[0].id
    for bad in ({}, {"beds": "abc"}, {"beds": ""}):
        with pytest.raises(service.UserError):
            service.edit_house(db, hid, "Simran", bad)
        db.rollback()
    service.edit_house(db, hid, "Simran", {"beds": "4", "property_type": "Multi-Family"}, "Checked with the agent")
    load({"listed_date": "2026-12-01", "beds": ""})
    assert exported(db)[0]["beds"] == "4"
    log = service.history(db, houses(db)[0])
    assert any(a.actor == "Simran" and a.field == "beds" and (a.old, a.new) == ("2", "4") for a in log)
    assert any("Checked with the agent" in a.reason for a in log)


def test_land_is_not_asked_for_bedrooms(db, load):
    load({"property_type": "Vacant Land", "beds": "", "baths": "", "sqft": ""})
    assert not reviews(db)


# --- outside help, with the network replaced
@pytest.fixture
def ai(monkeypatch):
    """A stand-in for the AI service that records what it was asked."""
    calls = []

    def fake(request, timeout):
        calls.append(request)
        return {"content": [{"type": "tool_use", "input": fake.answer}]}
    fake.answer = {"option": "A", "reason": "Three records agree."}
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(outside, "_get_json", fake)
    fake.calls = calls
    return fake


def price_conflict(db, load):
    load({}, {"source": "county_records"})
    load({"list_price": "240000", "listed_date": "2026-12-01"})
    return reviews(db, "conflict")[0]


def test_ai_suggests_once_and_changes_nothing(db, load, ai):
    review = price_conflict(db, load)
    before = service.export_csv(db)
    first, again = service.suggest(db, review.id), service.suggest(db, review.id)
    assert first.id == again.id and len(ai.calls) == 1
    assert "$156,000" in first.label and service.export_csv(db) == before
    sent = ai.calls[0].data.decode()
    assert "240,000" in sent and "County Records" in sent and "test-key" not in sent
    service.decide(db, review.id, "approve", "Simran", {"list_price": "156000"})
    assert service.ai_record(db) == (1, 1)


def test_disagreeing_with_the_ai_is_recorded(db, load, ai):
    review = price_conflict(db, load)
    service.suggest(db, review.id)
    service.decide(db, review.id, "approve", "Simran", {"list_price": "240000"})
    assert service.ai_record(db) == (0, 1) and exported(db)[0]["list_price"] == "240000"
    assert any("disagreed with the AI" in a.reason for a in db.scalars(select(Audit)))


def test_ai_on_two_addresses(db, load, ai):
    ai.answer = {"option": "same", "reason": "A typo."}
    load({}, {"address": "1525 Hickry Ln"})
    review = reviews(db, "near")[0]
    assert service.suggest(db, review.id).label == "They are the same house"
    service.decide(db, review.id, "reject", "Simran")
    assert service.ai_record(db) == (0, 1)


@pytest.mark.parametrize("answer", [{"option": "Z", "reason": "x"}, {"option": "A"}, {"option": "A", "reason": " "}])
def test_unusable_ai_answers_are_dropped(db, load, ai, answer):
    review = price_conflict(db, load)
    ai.answer = answer
    with pytest.raises(outside.Unavailable):
        service.suggest(db, review.id)
    db.rollback()
    assert db.scalar(select(Suggestion)) is None


def test_ai_daily_limit(db, load, ai, monkeypatch):
    review = price_conflict(db, load)
    monkeypatch.setattr(rules, "AI_DAILY_LIMIT", 0)
    with pytest.raises(service.UserError, match="daily limit"):
        service.suggest(db, review.id)
    assert not ai.calls


def test_without_a_key_ai_is_simply_off(db, load, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    review = price_conflict(db, load)
    assert not service.can_suggest(db, review)
    service.decide(db, review.id, "approve", "Simran")


def test_ai_is_not_asked_to_guess_a_missing_price(db, load, ai):
    load({"list_price": ""}, *[{"address": f"{n} Elm St"} for n in range(1, 5)])
    assert not service.can_suggest(db, reviews(db, "price")[0])


def census(monkeypatch, *zips):
    found = [{"addressComponents": {"zip": z}, "matchedAddress": f"1525 HICKORY LN, {z}"} for z in zips]
    monkeypatch.setattr(outside, "_get_json", lambda request, timeout: {"result": {"addressMatches": found}})


def test_zip_lookup_suggests_only_a_single_sensible_match(db, load, monkeypatch):
    load({"zip": ""})
    review = reviews(db, "gap")[0]
    for zips, expected in ((["76114"], "76114"), ([], None), (["76114", "76115"], None), (["10001"], None)):
        census(monkeypatch, *zips)
        found = service.find_zip(db, review)
        assert (found and found[0]) == expected
    assert exported(db)[0]["zip"] == ""  # looking up changes nothing


def test_zip_lookup_waits_for_the_address(db, load, monkeypatch):
    load({"zip": ""}, {"address": "1525 Hickry Ln"})
    with pytest.raises(service.UserError, match="Settle the address first"):
        service.find_zip(db, reviews(db, "gap")[0])


def test_outage_is_explained(monkeypatch):
    def down(request, timeout):
        raise TimeoutError
    monkeypatch.setattr(outside, "_get_json", down)
    with pytest.raises(outside.Unavailable, match="type the ZIP yourself"):
        outside.lookup_zip("1 A St", "Dallas", "TX")


def test_new_pages(db, load, ai, monkeypatch):
    import app as web
    from fastapi.testclient import TestClient
    web.app.dependency_overrides[web.get_db] = lambda: db
    try:
        client = TestClient(web.app)
        review = price_conflict(db, load)
        assert "Ask AI" in client.get(f"/reviews/{review.id}").text
        page = client.post(f"/reviews/{review.id}/suggest").text
        assert "Three records agree." in page and "Use list price $156,000" in page
        client.post("/imports", files={"file": ("z.csv", to_csv({"address": "7 Elm St", "zip": ""}), "text/csv")})
        gap = reviews(db, "gap")[0]
        census(monkeypatch, "76114")
        page = client.post(f"/reviews/{gap.id}/zip").text
        assert "Suggested ZIP: 76114" in page and 'value="76114"' in page
        assert f'action="/reviews/{gap.id}" id="decide"' in page  # saving must work from the lookup page too
        census(monkeypatch)
        assert "No match found" in client.post(f"/reviews/{gap.id}/zip").text
        assert "missing details accepted" in client.post("/reviews/accept-gaps", data={"actor": "S"}).text
        hid = houses(db)[0].id
        assert client.get(f"/houses/{hid}/edit").status_code == 200
        assert client.post(f"/houses/{hid}/edit", data={"beds": "x"}).status_code == 422
        assert "Saved" in client.post(f"/houses/{hid}/edit", data={"beds": "5"}).text
        assert client.get("/houses/nope/edit").status_code == 404
    finally:
        web.app.dependency_overrides.clear()
