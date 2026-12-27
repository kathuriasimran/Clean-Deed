import pytest
from conftest import BASE, TODAY

from cleaner.clean import clean_rows
from cleaner.match import conflicts, is_near_duplicate, survivorship, suspicious_price


def rec(**changes):
    return clean_rows([{**BASE, **changes}], TODAY)[0].data


@pytest.mark.parametrize("change", [
    {}, {"zip": ""}, {"beds": ""}, {"sqft": "2074"}, {"list_price": "179400"}, {"list_price": "12"}, {"repair_estimate": "30000"},
    {"year_built": "1987"}, {"rent_estimate_monthly": "3300"},
])
def test_compatible(change):
    assert conflicts(rec(), rec(**change)) == []


@pytest.mark.parametrize("change, field", [
    ({"zip": "76115"}, "zip"), ({"beds": "4"}, "beds"), ({"baths": "2"}, "baths"), ({"property_type": "Duplex"}, "property_type"),
    ({"year_built": "1988"}, "year_built"), ({"sqft": "2076"}, "sqft"), ({"lot_sqft": "6000"}, "lot_sqft"),
    ({"list_price": "179401"}, "list_price"), ({"arv_estimate": "300000"}, "arv_estimate"),
    ({"rent_estimate_monthly": "3400"}, "rent_estimate_monthly"), ({"repair_estimate": "90000"}, "repair_estimate"),
])
def test_conflicting_either_way_round(change, field):
    for a, b in ((rec(), rec(**change)), (rec(**change), rec())):
        assert [c["field"] for c in conflicts(a, b)] == [field]


def test_near_duplicates():
    base = "1525|hickory ln||fort worth|TX"
    assert is_near_duplicate(base, "1525|hickry ln||fort worth|TX").startswith("Street names are 9")
    assert is_near_duplicate(base, "1527|hickory ln||fort worth|TX") is None  # other house number
    assert is_near_duplicate(base, "1525|hickry ln||dallas|TX") is None       # other city
    assert is_near_duplicate(base, "1525|hickry ln|2|fort worth|TX") is None  # other unit
    assert is_near_duplicate("9|oak st|2|x|TX", "9|oak st|3|x|TX") is None     # two units
    assert is_near_duplicate("9|12th ave||x|TX", "9|13th ave||x|TX") is None   # two numbered streets
    assert "unit" in is_near_duplicate("9|oak st||x|TX", "9|oak st|3|x|TX")
    assert "street type" in is_near_duplicate("9|oak||x|TX", "9|oak st||x|TX")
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


def test_different_street_names_need_matching_details():
    a, b = "20|mlk blvd||atlanta|GA", "20|martin luther king jr blvd||atlanta|GA"
    assert is_near_duplicate(a, b, rec(), rec())
    assert is_near_duplicate(a, b, rec(), rec(zip="")) is None
    assert is_near_duplicate(a, b, rec(), rec(year_built="1950")) is None


def test_deal_check_catches_what_percentages_miss():
    house = dict(arv_estimate="250000", repair_estimate="45000")
    [found] = conflicts(rec(**house, list_price="200000"), rec(**house, list_price="215000"))  # 7.5% apart
    assert "$5,000 or -$10,000" in found["text"]
    assert conflicts(rec(arv_estimate="420000", repair_estimate="53000", list_price="322000"),
                     rec(arv_estimate="420000", repair_estimate="53000", list_price="341000")) == []
