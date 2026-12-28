"""Rules added after going through every rule with real listings in mind."""
import pytest
from conftest import to_csv
from sqlalchemy import select
from test_workflow import exported, houses, reviews

from cleaner import outside, rules, service
from cleaner.models import Audit, House, Review, Suggestion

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
        page = client.get(f"/reviews/{gap.id}").text
        assert f'data-url="/reviews/{gap.id}/zip"' in page and f'action="/reviews/{gap.id}" id="decide"' in page
        assert client.post(f"/reviews/{gap.id}/zip").json()["zip"] == "76114"
        census(monkeypatch)
        assert "No ZIP suggestion" in client.post(f"/reviews/{gap.id}/zip").json()["message"]
        assert "zip" not in client.post("/reviews/nope/zip").json()
        odd = client.post("/imports", files={"file": ("size.csv", to_csv({"address": "8 Oak St", "sqft": "45000", "baths": ""}), "text/csv")}).text
        assert "What this file needs from you" in odd and "question for you from this file" in odd
        mine = client.get("/reviews?file=" + odd.split("/reviews?file=")[1].split('"')[0]).text
        assert "8 Oak St" in mine and "7 Elm St" not in mine and "Missing: baths, square feet" in mine
        page = client.get("/reviews/" + mine.split('class="row" href="/reviews/')[1].split('"')[0]).text
        assert "The file left this empty." in page and "We didn&#39;t use it: 45,000 square feet does not fit" in page.replace("didn't", "didn&#39;t")
        tab = client.get("/reviews?kind=gap").text
        assert tab.index("Accept all missing") < tab.index('class="list"') and "Accept all missing" not in client.get("/reviews").text
        assert "missing details accepted" in client.post("/reviews/accept-gaps", data={"actor": "S"}).text
        hid = houses(db)[0].id
        assert client.get(f"/houses/{hid}/edit").status_code == 200
        assert client.post(f"/houses/{hid}/edit", data={"beds": "x"}).status_code == 422
        assert "Saved" in client.post(f"/houses/{hid}/edit", data={"beds": "5"}).text
        assert client.get("/houses/nope/edit").status_code == 404
    finally:
        web.app.dependency_overrides.clear()


# --- the same records again, week after week
def test_price_cut_with_the_old_listing_date_counts(db, load):
    load({})
    load({"list_price": "150000", "status": "Sold", "days_listed": "35"}, name="b.csv")
    [row] = exported(db)
    assert (row["list_price"], row["status"]) == ("150000", "Sold")


@pytest.mark.parametrize("decision, price", [("approve", "156000"), ("reject", "156000"), ("approve", "250000")])
def test_an_answered_question_is_not_asked_again(db, load, decision, price):
    load({})
    other = {"list_price": "250000", "listed_date": "2026-07-01"}
    load(other, name="b.csv")
    service.decide(db, reviews(db, "conflict")[0].id, decision, "Simran", {"list_price": price})
    for week in ("40", "47"):  # only days listed moves on
        load({"days_listed": week}, {**other, "days_listed": week}, name=f"{week}.csv")
        assert not reviews(db) and exported(db)[0]["list_price"] == price
    load({**other, "list_price": "300000"}, name="new.csv")  # real news still gets a question
    assert len(reviews(db, "conflict")) == 1


def test_a_removed_house_stays_away_until_there_is_news(db, load):
    rest = [{"address": f"{n} Elm St", "year_built": str(1950 + n)} for n in range(1, 5)]  # too many bad rows would hold the file
    load({"list_price": ""}, *rest)
    service.decide(db, reviews(db, "price")[0].id, "reject", "Simran")
    load({"list_price": "", "days_listed": "40"}, *rest, name="b.csv")
    assert len(exported(db)) == 4 and not reviews(db)
    load({"list_price": "156000"}, name="c.csv")
    assert any(r["address"] == "1525 Hickory Ln" for r in exported(db))


@pytest.mark.parametrize("right", ["1525 Walnut Dr", "1525 Wallnut Dr"])
def test_the_person_picks_the_spelling(db, load, right):
    load({"address": "1525 Walnut Dr"}, {"address": "1525 Wallnut Dr"})
    review = reviews(db, "near")[0]
    with pytest.raises(service.UserError, match="one of the two"):
        service.decide(db, review.id, "approve", "Simran", {"address": "9 Other St"})
    db.rollback()
    service.decide(db, review.id, "approve", "Simran", {"address": right})
    load({"address": "1525 Wallnut Dr", "days_listed": "40"}, name="b.csv")
    assert [r["address"] for r in exported(db)] == [right] and not reviews(db)


@pytest.mark.parametrize("old_removal", [False, True])
def test_a_removed_house_can_be_put_back(db, load, old_removal):
    load({"sqft": "", "beds": ""}, {"address": "1 Elm St"})
    before = {r["address"]: r for r in exported(db)}
    review = reviews(db, "gap")[0]
    hid = review.house
    service.decide(db, review.id, "reject", "Simran")
    assert len(exported(db)) == 1
    house = db.get(House, hid)
    if old_removal:  # removed by the version before this one
        house.data = {k: v for k, v in house.data.items() if k != "removed_records"}
        db.commit()
    service.restore_house(db, hid, "Simran")
    assert {r["address"]: r for r in exported(db)} == before
    assert len(reviews(db, "gap")) == 1  # still unknown, so it is asked again
    assert any(a.action == "restore" and a.actor == "Simran" for a in service.history(db, house))
    with pytest.raises(service.UserError, match="nothing to put back"):
        service.restore_house(db, hid, "Simran")


def test_putting_back_reopens_what_was_in_doubt(db, load):
    load({"address": "1525 Walnut Dr", "sqft": "", "beds": ""}, {"address": "1525 Wallnut Dr", "sqft": "", "beds": ""})
    near = reviews(db, "near")[0]
    ready = [r["address"] for r in exported(db)]
    gap = next(r for r in reviews(db, "gap") if r.house == near.other_house)
    service.decide(db, gap.id, "reject", "Simran")
    assert not reviews(db, "near")
    service.restore_house(db, gap.house, "Simran")
    assert len(reviews(db, "near")) == 1 and [r["address"] for r in exported(db)] == ready


def test_a_house_without_a_price_comes_back_held(db, load):
    rest = [{"address": f"{n} Elm St", "year_built": str(1950 + n)} for n in range(1, 5)]
    load({"list_price": ""}, *rest)
    review = reviews(db, "price")[0]
    service.decide(db, review.id, "reject", "Simran")
    assert service.restore_house(db, review.house, "Simran").held and len(reviews(db, "price")) == 1 and len(exported(db)) == 4


def test_ai_notes_on_the_review_list(db, load, ai):
    import app as web
    from fastapi.testclient import TestClient
    web.app.dependency_overrides[web.get_db] = lambda: db
    try:
        client = TestClient(web.app)
        review = price_conflict(db, load)
        load({"address": "7 Elm St", "baths": ""}, name="gap.csv")
        page = client.get("/reviews").text
        assert "Ask AI about 1 question<" in page and page.count('data-ask="') == 1  # a missing detail is not offered
        before = service.export_csv(db)
        assert client.post(f"/reviews/{review.id}/hint").json()["hint"].startswith("AI suggests: List price $156,000")
        page = client.get("/reviews").text
        assert "AI suggests: List price $156,000" in page and 'data-ask="' not in page and len(ai.calls) == 1
        assert service.export_csv(db) == before and len(reviews(db, "conflict")) == 1
        assert "message" in client.post(f"/reviews/{reviews(db, 'gap')[0].id}/hint").json()
    finally:
        web.app.dependency_overrides.clear()


@pytest.fixture()
def gemini(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("AI_MODEL", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", " free-key\n")  # pasted with a stray space
    return monkeypatch


def test_a_free_gemini_key_works_too(gemini):
    import json
    sent = []

    def reply(request, timeout):
        sent.append(request)
        return {"candidates": [{"content": {"parts": [{"text": "hidden", "thought": True}, {"text": '{"option": "A", '}, {"text": '"reason": "Newest."}'}]}}]}
    gemini.setattr(outside, "_get_json", reply)
    assert outside.ai_enabled() and outside.ask_ai("Which one?", {"A": "x", "B": "y"}) == ("A", "Newest.")
    body = json.loads(sent[0].data)
    assert sent[0].get_header("X-goog-api-key") == "free-key" and "free-key" not in sent[0].full_url
    assert body["generationConfig"]["responseFormat"]["text"]["schema"]["properties"]["option"]["enum"] == ["A", "B", "not_sure"]


@pytest.mark.parametrize("code, says", [(400, "key is right"), (403, "refused"), (429, "limit"), (503, "isn't answering")])
def test_ai_problems_are_explained(gemini, code, says):
    from urllib.error import HTTPError

    def fail(request, timeout):
        raise HTTPError(request.full_url, code, "no", {}, None)
    gemini.setattr(outside, "_get_json", fail)
    with pytest.raises(outside.Unavailable, match=says):
        outside.ask_ai("Which one?", {"A": "x"})


@pytest.mark.parametrize("bad", [{}, {"candidates": []}, {"candidates": [{"finishReason": "SAFETY"}]}, {"candidates": [{"content": {"parts": [{"text": "not json"}]}}]}])
def test_a_broken_gemini_reply_is_handled(gemini, bad):
    gemini.setattr(outside, "_get_json", lambda request, timeout: bad)
    with pytest.raises(outside.Unavailable):
        outside.ask_ai("Which one?", {"A": "x"})


def test_the_ai_is_not_told_about_the_deal(db, load, ai):
    load({"list_price": "150000", "arv_estimate": "190000", "repair_estimate": "35000"})
    load({"list_price": "159000", "arv_estimate": "190000", "repair_estimate": "35000", "listed_date": "2026-07-01"}, name="b.csv")
    review = reviews(db, "conflict")[0]
    assert any("money left over" in x["text"] for x in review.reasons)  # the person still sees it
    service.suggest(db, review.id)
    sent = ai.calls[-1].data.decode()
    assert "money left over" not in sent and "different prices" in sent
