import pytest
from conftest import BASE, TODAY

from cleaner.clean import (BadFile, canonical_address, check_zip, city_corrections, clean_rows, date_orders,
                           parse_date, parse_number, read_csv)


@pytest.mark.parametrize("a, b", [
    ("1525 Hickory Lane", "1525 HICKORY LN"), ("8302 ash avenue ", "8302  Ash Ave."),
    ("12 North Main Street", "12 N Main St"), ("5 Oak St Apt 2", "5 Oak Street #2"),
])
def test_same_address_written_differently(a, b):
    assert canonical_address(a) == canonical_address(b)


@pytest.mark.parametrize("a, b", [
    ("1525 Hickory Ln", "1527 Hickory Ln"), ("5 Oak St Unit 2", "5 Oak St Unit 3"), ("5 Oak St", "5 Oak Ave"),
])
def test_different_addresses_stay_different(a, b):
    assert canonical_address(a) != canonical_address(b)


def test_address_needs_a_house_number():
    assert canonical_address("Larkspur Lane") is None


@pytest.mark.parametrize("text, number", [("$144,000.0", 144000), ("2,630 sqft", 2630), ("250k", 250000), ("1.5", 1.5), ("call", None), ("1e5", None)])
def test_numbers(text, number):
    assert parse_number(text) == number


def test_zip():
    assert check_zip("75236-9363", "TX") == ("75236", None)
    assert check_zip("6416", "MO")[0] is None      # four digits: we don't guess the fifth
    assert check_zip("10001", "TX")[0] is None     # New York ZIP on a Texas house
    assert check_zip("10001", "CA")[0] is None     # every state is checked
    assert check_zip("10001", "NY")[0] == "10001"
    assert check_zip("2139", "MA") == ("02139", None)  # spreadsheets drop the first zero


def test_file_teaches_the_date_order_per_separator():
    orders = date_orders(["27-12-2025", "03-04-2026", "5/25/2026"])
    assert orders == {"-": "DMY", "/": "MDY"}
    assert parse_date("03-04-2026", orders)[0].isoformat() == "2026-04-03"
    assert parse_date("03/04/2026", orders)[0].isoformat() == "2026-03-04"


def test_unprovable_dates_are_not_guessed():
    assert parse_date("03-04-2026", {}) == (None, "ambiguous")
    assert date_orders(["27-12-2025", "12-27-2025"]) == {}  # the file contradicts itself
    assert parse_date("31-02-2026", {})[1] == "invalid"


def test_city_typo_needs_a_much_more_common_twin():
    rows = [{"city": "Kansas City", "state": "MO"}] * 6 + [{"city": "Kansas Cty", "state": "MO"}, {"city": "Ft Worth", "state": "TX"}]
    assert city_corrections(rows, set()) == {("kansas cty", "MO"): "kansas city"}
    assert clean_rows([{**BASE, "city": "Ft Worth "}], TODAY)[0].data["city"] == "Fort Worth"
    assert city_corrections([{"city": "Kansas Cty", "state": "MO"}], {("kansas city", "MO")}) != {}  # learned from earlier imports


def test_impossible_is_blanked_and_recorded():
    row = clean_rows([{**BASE, "list_price": "9999999", "sqft": "45000"}], TODAY)[0]
    assert row.data["list_price"] is None and row.data["sqft"] is None
    assert {i["type"]: i["before"] for i in row.issues} == {"list_price_invalid": "9999999", "sqft_invalid": "45000"}


def test_future_date_is_flagged():
    row = clean_rows([{**BASE, "listed_date": "2027-01-05"}], TODAY)[0]
    assert row.data["listed_date"] is None and row.issues[0]["type"] == "date_future"


def test_clean_row_has_no_issues():
    assert clean_rows([dict(BASE)], TODAY)[0].issues == []


def test_unreadable_files_are_refused():
    for content, words in ((b"", "CSV"), (b"PK\x03\x04\x00\x00", "CSV"), (b"address,city\n1 A St,X", "missing these columns"),
                           (b"address,city,state,list_price,source\n", "no rows")):
        with pytest.raises(BadFile, match=words):
            read_csv(content)


def test_other_header_styles_and_separators():
    rows = read_csv("\ufeffStreet Address;City;State;Asking Price;Source;Zip Code\n1 A St;X;TX;1;y;2".encode())
    assert rows[0]["address"] == "1 A St" and rows[0]["list_price"] == "1" and rows[0]["zip"] == "2"


@pytest.mark.parametrize("price, arv, kept", [
    ("9999999", "256000", None),        # filler: 39 times what the house is worth
    ("9999999", "12000000", 9999999),   # the same number on a real luxury home
    ("6000000", "", None),              # nothing supports it, so a person decides
    ("4900000", "", 4900000),
])
def test_very_high_price_needs_support(price, arv, kept):
    assert clean_rows([{**BASE, "list_price": price, "arv_estimate": arv}], TODAY)[0].data["list_price"] == kept


@pytest.mark.parametrize("change, field, kept", [
    ({"list_price": "8000", "arv_estimate": "30000"}, "list_price", 8000),     # a run-down house really can be this cheap
    ({"list_price": "8000"}, "list_price", None),
    ({"sqft": "45000", "lot_sqft": "12540"}, "sqft", None),
    ({"sqft": "20000", "lot_sqft": "200000"}, "sqft", 20000),
    ({"sqft": "20000", "lot_sqft": ""}, "sqft", None),
    ({"sqft": "240", "beds": "0"}, "sqft", 240),
    ({"sqft": "240", "beds": "3"}, "sqft", None),
    ({"year_built": "2028"}, "year_built", 2028),                              # under construction
    ({"year_built": "2090"}, "year_built", None),
    ({"property_type": "Multi-Family"}, "property_type", "Multi-Family"),
    ({"property_type": "condo"}, "property_type", "Condo"),
    ({"status": "Under Contract"}, "status", "Pending"),
])
def test_values_are_judged_against_the_house(change, field, kept):
    assert clean_rows([{**BASE, **change}], TODAY)[0].data[field] == kept


def test_every_state_has_zip_prefixes():
    from cleaner import rules
    from cleaner.clean import STATES
    assert set(rules.ZIP_PREFIXES) == set(STATES.values())
    assert check_zip("90210", "CA")[0] and check_zip("20233", "DC")[0] and check_zip("02903", "RI")[0]


def test_fifth_and_5th_are_the_same():
    assert canonical_address("300 Fifth Ave") == canonical_address("300 5th Avenue")
