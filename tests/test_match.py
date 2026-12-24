import pytest
from conftest import BASE, TODAY

from cleaner.clean import clean_rows
from cleaner.match import conflicts, is_near_duplicate, survivorship, suspicious_price


def rec(**changes):
    return clean_rows([{**BASE, **changes}], TODAY)[0].data


@pytest.mark.parametrize("change", [
    {}, {"zip": ""}, {"beds": ""}, {"sqft": "2074"}, {"list_price": "179400"}, {"list_price": "12"}, {"repair_estimate": "90000"},
])
def test_compatible(change):
    assert conflicts(rec(), rec(**change)) == []


@pytest.mark.parametrize("change, field", [
    ({"zip": "76115"}, "zip"), ({"beds": "4"}, "beds"), ({"baths": "2"}, "baths"), ({"property_type": "Duplex"}, "property_type"),
    ({"year_built": "1987"}, "year_built"), ({"sqft": "2076"}, "sqft"), ({"lot_sqft": "6000"}, "lot_sqft"),
    ({"list_price": "179401"}, "list_price"), ({"arv_estimate": "300000"}, "arv_estimate"),
])
def test_conflicting_either_way_round(change, field):
    for a, b in ((rec(), rec(**change)), (rec(**change), rec())):
        assert [c["field"] for c in conflicts(a, b)] == [field]


def test_near_duplicates():
    base = "1525|hickory ln||fort worth|TX"
    assert is_near_duplicate(base, "1525|hickry ln||fort worth|TX") > 90
    assert is_near_duplicate(base, "1527|hickory ln||fort worth|TX") is None  # other house number
    assert is_near_duplicate(base, "1525|hickry ln||dallas|TX") is None       # other city
    assert is_near_duplicate(base, "1525|hickry ln|2|fort worth|TX") is None  # other unit
    assert is_near_duplicate(base, "1525|maple dr||fort worth|TX") is None


def test_physical_facts_follow_source_rank_not_date():
    golden, _ = survivorship([rec(source="county_records", sqft="1976", listed_date="2026-01-01"),
                              rec(source="manual entry", sqft="2000", listed_date="2026-11-01")])
    assert golden["sqft"] == 1976


def test_market_facts_follow_newest_valid_date():
    golden, why = survivorship([rec(source="agent spreadsheet", list_price="156000", listed_date="2026-01-01"),
                                rec(source="county_records", list_price="150000", listed_date="2026-11-01"),
                                rec(source="LEGACY", list_price="149000", listed_date="2027-09-01")])  # future: ignored
    assert (golden["list_price"], golden["source"]) == (150000, "County Records")
    assert "newest" in why["list_price"]


def test_market_tie_uses_market_rank():
    golden, _ = survivorship([rec(source="county_records", list_price="150000"), rec(source="agent spreadsheet", list_price="156000")])
    assert golden["list_price"] == 156000


def test_blank_never_beats_a_value_and_person_beats_all():
    records = [rec(source="county_records", beds="", list_price="$12", listed_date="2026-12-01"), rec(source="manual entry")]
    golden, _ = survivorship(records)
    assert (golden["beds"], golden["list_price"]) == (2, 156000)
    assert survivorship(records, {"beds": 5})[0]["beds"] == 5


def test_suspicious_price():
    assert suspicious_price({"list_price": 18500, "arv_estimate": 262000})
    assert not suspicious_price({"list_price": 156000, "arv_estimate": 254000})


def test_reviewed_price_credits_the_newest_source_that_had_it():
    agent = rec(source="agent spreadsheet", listed_date="2026-08-13")
    county = rec(source="county_records", listed_date="2026-06-14")
    feed = rec(source="Partner Feed", list_price="240000", listed_date="2026-12-14")
    for records in ([agent, county, feed], [county, feed, agent], [feed, agent, county]):  # order must not matter
        assert survivorship(records, {"list_price": 156000})[0]["source"] == "Agent Listing"
