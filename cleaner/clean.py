"""Turn one raw row into a clean row plus a list of everything that was found.

Nothing here touches the database. Each issue has a severity:
  fixed  - only the format was wrong; the meaning is certain, so it was corrected
  flag   - the value is missing, impossible or doubtful; it is blanked or needs a human
  reject - the row cannot be tied to a house at all
"""
import csv
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date

from rapidfuzz import fuzz

from . import rules

SUFFIXES = {
    "street": "st", "str": "st", "avenue": "ave", "av": "ave", "drive": "dr", "lane": "ln",
    "court": "ct", "boulevard": "blvd", "road": "rd", "place": "pl", "terrace": "ter",
    "circle": "cir", "parkway": "pkwy", "highway": "hwy", "trail": "trl", "square": "sq",
}
DIRECTIONS = {"north": "n", "south": "s", "east": "e", "west": "w"}
CITY_WORDS = {"ft": "fort", "st": "saint", "mt": "mount"}
STATES = dict(p.split(":") for p in (
    "alabama:AL|alaska:AK|arizona:AZ|arkansas:AR|california:CA|colorado:CO|connecticut:CT|delaware:DE|"
    "florida:FL|georgia:GA|hawaii:HI|idaho:ID|illinois:IL|indiana:IN|iowa:IA|kansas:KS|kentucky:KY|"
    "louisiana:LA|maine:ME|maryland:MD|massachusetts:MA|michigan:MI|minnesota:MN|mississippi:MS|"
    "missouri:MO|montana:MT|nebraska:NE|nevada:NV|new hampshire:NH|new jersey:NJ|new mexico:NM|"
    "new york:NY|north carolina:NC|north dakota:ND|ohio:OH|oklahoma:OK|oregon:OR|pennsylvania:PA|"
    "rhode island:RI|south carolina:SC|south dakota:SD|tennessee:TN|texas:TX|utah:UT|vermont:VT|"
    "virginia:VA|washington:WA|west virginia:WV|wisconsin:WI|wyoming:WY|district of columbia:DC"
).split("|"))
PROPERTY_TYPES = {
    "single family": "Single Family", "sfh": "Single Family", "sfr": "Single Family",
    "single family home": "Single Family", "townhouse": "Townhouse", "townhome": "Townhouse",
    "town house": "Townhouse", "duplex": "Duplex",
}
STATUSES = {"new": "New", "active": "Active", "pending": "Pending"}
BLANKS = {"", "n/a", "na", "null", "none", "nan", "-", "--", "?", "unknown", "tbd"}
HEADER_ALIASES = {
    "price": "list_price", "asking_price": "list_price", "arv": "arv_estimate", "zip_code": "zip",
    "zipcode": "zip", "bedrooms": "beds", "bathrooms": "baths", "square_feet": "sqft",
    "street_address": "address", "type": "property_type",
}
REQUIRED_COLUMNS = ["address", "city", "state", "list_price", "source"]
NUMBERS = list(rules.VALID_RANGE)

ISSUE_LABELS = {
    "address_format": "Address format", "city_name": "City spelling or casing",
    "state_format": "State format", "zip_format": "ZIP+4 shortened", "zip_missing": "ZIP missing",
    "zip_invalid": "ZIP wrong", "number_format": "Number written as text",
    "date_format": "Date format", "date_ambiguous": "Date unclear", "date_invalid": "Date unreadable",
    "date_future": "Listing date in the future", "date_missing": "Listing date missing",
    "text_format": "Label format", "unknown_label": "Unknown label",
    "source_unknown": "Source unknown", "cannot_identify": "No usable address",
    **{f"{f}_missing": f"{n} missing" for f, n in (
        ("beds", "Beds"), ("baths", "Baths"), ("sqft", "Square feet"), ("list_price", "List price"),
        ("year_built", "Year built"), ("lot_sqft", "Lot size"), ("arv_estimate", "ARV"),
        ("repair_estimate", "Repair estimate"), ("rent_estimate_monthly", "Rent estimate"),
        ("days_listed", "Days listed"), ("property_type", "Property type"), ("status", "Status"))},
    **{f"{f}_invalid": f"{n} impossible" for f, n in (
        ("beds", "Beds"), ("baths", "Baths"), ("sqft", "Square feet"), ("list_price", "List price"),
        ("year_built", "Year built"), ("lot_sqft", "Lot size"), ("arv_estimate", "ARV"),
        ("repair_estimate", "Repair estimate"), ("rent_estimate_monthly", "Rent estimate"),
        ("days_listed", "Days listed"))},
}


class BadFile(ValueError):
    """The upload cannot be read at all. The message is shown to the user."""


@dataclass
class CleanRow:
    row_number: int
    raw: dict
    data: dict = field(default_factory=dict)
    issues: list = field(default_factory=list)
    key: str | None = None  # canonical address|city|state; None when rejected

    def note(self, type_, severity, field_, before, after, message):
        self.issues.append({"type": type_, "severity": severity, "field": field_,
                            "before": before, "after": after, "message": message})


def read_csv(content: bytes) -> list[dict]:
    if len(content) > rules.MAX_BYTES:
        raise BadFile("This file is larger than 4 MB. Split it and import the parts.")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("latin-1")
    if not text.strip() or "\x00" in text:
        raise BadFile("This doesn't look like a CSV file. Save it as CSV and try again.")
    first_line = text.lstrip().splitlines()[0]
    delimiter = max(",;\t|", key=first_line.count)
    try:
        table = [r for r in csv.reader(io.StringIO(text), delimiter=delimiter) if any(c.strip() for c in r)]
    except csv.Error as error:
        raise BadFile(f"The file could not be read as CSV: {error}") from error
    header = []
    for name in table[0]:
        name = re.sub(r"[\s\-]+", "_", name.strip().lower())
        header.append(HEADER_ALIASES.get(name, name))
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise BadFile(f"The file is missing these columns: {', '.join(missing)}. Nothing was imported.")
    if len(table) == 1:
        raise BadFile("The file has a header but no rows.")
    if len(table) - 1 > rules.MAX_ROWS:
        raise BadFile(f"The file has more than {rules.MAX_ROWS:,} rows. Split it and import the parts.")
    return [dict(zip(header, r + [""] * (len(header) - len(r)))) for r in table[1:]]


def _blank(value) -> bool:
    return str(value or "").strip().lower() in BLANKS


def _squash(value) -> str:
    return " ".join(str(value or "").split())


# --- Address -----------------------------------------------------------------------------
def canonical_address(value: str) -> tuple[str, str, str] | None:
    """Return (house number, street, unit) in lower case, or None if there is no house number."""
    text = re.sub(r"[.,]", " ", _squash(value).lower())
    unit = ""
    found = re.search(r"\s(?:apt|apartment|unit|ste|suite|#)\s*#?\s*([\w-]+)\s*$", text)
    if found:
        unit, text = found.group(1), text[:found.start()]
    words = text.split()
    if len(words) < 2 or not re.fullmatch(r"\d+[a-z]?(-\d+)?", words[0]):
        return None
    number, street = words[0], words[1:]
    street[-1] = SUFFIXES.get(street[-1], street[-1])
    if len(street) > 1:
        street[0] = DIRECTIONS.get(street[0], street[0]) if len(street) > 2 else street[0]
    return number, " ".join(street), unit


def display_address(number: str, street: str, unit: str) -> str:
    words = [w if w[0].isdigit() else w.capitalize() for w in street.split()]
    return " ".join([number.upper(), *words]) + (f" Unit {unit.upper()}" if unit else "")


def split_key(key: str) -> tuple[str, str, str, str, str]:
    """(house number, street, unit, city, state)"""
    return tuple(key.split("|"))


# --- City ----------------------------------------------------------------------------------
def _city_words(value: str) -> str:
    words = re.sub(r"[^a-z ]", " ", _squash(value).lower()).split()
    if words:
        words[0] = CITY_WORDS.get(words[0], words[0])
    return " ".join(words)


def city_corrections(rows: list[dict], known: set[tuple[str, str]]) -> dict:
    """Map misspelled (city, state) to the right city.

    A name is a typo when it is very close to a city we already trust, or to one that is at least
    three times as common in the same file and state.
    """
    counts = Counter((_city_words(r.get("city")), _state(r.get("state"))) for r in rows)
    fixes = {}
    for (city, state), count in counts.items():
        if len(city) < 5 or (city, state) in known:
            continue
        options = [(fuzz.ratio(city, other), n, other) for (other, s), n in counts.items()
                   if s == state and other != city and n >= 3 * count]
        options += [(fuzz.ratio(city, other), 10**9, other) for other, s in known if s == state]
        options = [o for o in options if o[0] >= 88]
        if options:
            fixes[(city, state)] = max(options)[2]
    return fixes


def _state(value) -> str:
    text = _squash(value).lower().replace(".", "")
    return STATES.get(text, text.upper())


# --- Numbers, ZIPs and dates ------------------------------------------------------------------
def parse_number(value) -> float | int | None:
    text = re.sub(r"(?i)sq\.?\s*ft\.?|sqft|[$,\s]", "", str(value))
    scale = 1
    if re.fullmatch(r"-?\d+(\.\d+)?[kK]", text):
        text, scale = text[:-1], 1000
    if not re.fullmatch(r"-?\d+(\.\d+)?", text):
        return None
    number = float(text) * scale
    return int(number) if number == int(number) else number


def check_number(field_: str, value, reviewer: bool = False) -> tuple[float | int | None, str | None]:
    """Return (number, problem). A reviewer may enter prices an import would reject."""
    number = parse_number(value)
    low, high = rules.REVIEWER_PRICE_RANGE if reviewer and field_ == "list_price" else rules.VALID_RANGE[field_]
    if number is None:
        return None, f"'{value}' is not a number"
    if not low <= number <= high:
        return None, f"{number:,} is outside the possible range {low:,} to {high:,}"
    return number, None


def check_zip(value, state: str) -> tuple[str | None, str | None]:
    text = re.sub(r"\.0$", "", _squash(value))
    match = re.fullmatch(r"(\d{5})(?:-?\d{4})?", text)
    if not match:
        return None, f"'{text}' is not a 5-digit ZIP"
    prefix = int(match.group(1)[:3])
    ranges = rules.ZIP_PREFIXES.get(state)
    if ranges and not any(a <= prefix <= b for a, b in ranges):
        return None, f"{match.group(1)} is not a {state} ZIP"
    return match.group(1), None


def date_orders(values: list[str]) -> dict[str, str]:
    """Learn from the file whether 03-04-2026 means day first or month first, per separator.

    03-04 alone is ambiguous, but 25-04 proves day first. If every provable date with that
    separator agrees, the ambiguous ones follow. If they disagree, nothing is assumed.
    """
    votes = defaultdict(set)
    for value in values:
        match = re.fullmatch(r"(\d{1,2})([-/.])(\d{1,2})\2\d{4}", _squash(value))
        if match:
            first, sep, second = int(match[1]), match[2], int(match[3])
            if first > 12 >= second:
                votes[sep].add("DMY")
            elif second > 12 >= first:
                votes[sep].add("MDY")
    return {sep: orders.pop() for sep, orders in votes.items() if len(orders) == 1}


def parse_date(value: str, orders: dict[str, str]) -> tuple[date | None, str | None]:
    """Return (date, problem) where problem is 'ambiguous' or 'invalid'."""
    text = _squash(value)
    match = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[T ].*)?", text)
    try:
        if match:
            return date(int(match[1]), int(match[2]), int(match[3])), None
        match = re.fullmatch(r"(\d{1,2})([-/.])(\d{1,2})\2(\d{4})", text)
        if not match:
            return None, "invalid"
        first, sep, second, year = int(match[1]), match[2], int(match[3]), int(match[4])
        if first > 12:
            order = "DMY"
        elif second > 12:
            order = "MDY"
        elif first == second:
            order = "MDY"
        else:
            order = orders.get(sep)
        if not order:
            return None, "ambiguous"
        day, month = (first, second) if order == "DMY" else (second, first)
        return date(year, month, day), None
    except ValueError:
        return None, "invalid"


# --- One whole file ------------------------------------------------------------------------------
def clean_rows(rows: list[dict], today: date, known_cities: set[tuple[str, str]] = frozenset()) -> list[CleanRow]:
    city_fix = city_corrections(rows, set(known_cities))
    orders = date_orders([r.get("listed_date", "") for r in rows])
    states_of_city = defaultdict(set)
    for r in rows:
        if not _blank(r.get("state")):
            states_of_city[_city_words(r.get("city"))].add(_state(r.get("state")))
    return [_clean_row(n, r, today, city_fix, orders, states_of_city) for n, r in enumerate(rows, start=2)]


def _clean_row(number, raw, today, city_fix, orders, states_of_city) -> CleanRow:
    row = CleanRow(number, raw)
    data = row.data
    _clean_location(row, city_fix, states_of_city)
    _clean_zip(row)
    for name in NUMBERS:
        _clean_number(row, name)
    _check_high_price(row)
    _clean_label(row, "property_type", PROPERTY_TYPES)
    _clean_label(row, "status", STATUSES)
    _clean_source(row)
    _clean_date(row, today, orders)
    data["original_id"] = _squash(raw.get("id"))
    data["record_id"] = _squash(raw.get("record_id"))
    return row


def _clean_location(row, city_fix, states_of_city):
    raw, data = row.raw, row.data
    city, state = _city_words(raw.get("city")), "" if _blank(raw.get("state")) else _state(raw.get("state"))
    if not state and len(states_of_city.get(city, ())) == 1:
        state = next(iter(states_of_city[city]))
        row.note("state_format", "fixed", "state", raw.get("state", ""), state, "Every other row for this city has this state")
    elif state and state != raw.get("state"):
        row.note("state_format", "fixed", "state", raw.get("state"), state, "Written as a two-letter code")
    city = city_fix.get((city, state), city)
    parts = None if _blank(raw.get("address")) else canonical_address(raw["address"])
    data.update(address=display_address(*parts) if parts else None, city=city.title() or None, state=state or None)

    problems = [text for bad, text in (
        (not parts, "no street address with a house number"),
        (not city or _blank(raw.get("city")), "no city"),
        (state not in STATES.values(), "no valid state")) if bad]
    if problems:
        row.note("cannot_identify", "reject", "address", raw.get("address", ""), None,
                 f"Cannot tell which house this is: {', '.join(problems)}")
        return
    if data["address"] != raw["address"]:
        row.note("address_format", "fixed", "address", raw["address"], data["address"], "Standard casing and street abbreviation")
    if data["city"] != raw["city"]:
        row.note("city_name", "fixed", "city", raw["city"], data["city"], "Matched to the standard city name")
    row.key = "|".join([*parts, city, state])


def _clean_zip(row):
    value = row.raw.get("zip")
    if _blank(value):
        row.data["zip"] = None
        row.note("zip_missing", "flag", "zip", "", None, "No ZIP code")
        return
    row.data["zip"], problem = check_zip(value, row.data["state"])
    if problem:
        row.note("zip_invalid", "flag", "zip", value, None, problem)
    elif row.data["zip"] != value:
        row.note("zip_format", "fixed", "zip", value, row.data["zip"], "Kept the 5-digit ZIP")


def _clean_number(row, name):
    value = row.raw.get(name)
    if _blank(value):
        row.data[name] = None
        row.note(f"{name}_missing", "flag", name, "", None, "No value")
        return
    row.data[name], problem = check_number(name, value)
    if problem:
        row.note(f"{name}_invalid", "flag", name, value, None, problem)
    elif not re.fullmatch(r"\d+(\.\d+)?", value.strip()):
        row.note("number_format", "fixed", name, value, row.data[name], "Read as a plain number")


def _check_high_price(row):
    price, arv = row.data["list_price"], row.data["arv_estimate"]
    if not price or price <= rules.HIGH_PRICE:
        return
    low, high = rules.SUSPICIOUS_PRICE_TO_ARV
    if arv and low <= price / arv <= high:
        return
    row.data["list_price"] = None
    support = f"is {price / arv:,.0f} times the after-repair value {arv:,}" if arv else "has no after-repair value to support it"
    row.note("list_price_invalid", "flag", "list_price", row.raw["list_price"], None,
             f"{price:,} is above {rules.HIGH_PRICE:,} and {support}")


def _clean_label(row, name, allowed):
    value = row.raw.get(name)
    if _blank(value):
        row.data[name] = None
        row.note(f"{name}_missing", "flag", name, "", None, "No value")
        return
    label = allowed.get(re.sub(r"[\s_\-]+", " ", value.strip().lower()))
    row.data[name] = label
    if label is None:
        row.note("unknown_label", "flag", name, value, None, f"'{value}' is not a known {name.replace('_', ' ')}")
    elif label != value:
        row.note("text_format", "fixed", name, value, label, "Standard label")


def _clean_source(row):
    value = row.raw.get("source", "")
    label = rules.SOURCES.get(re.sub(r"[\s_\-]+", " ", value.strip().lower()))
    row.data["source"] = label or _squash(value).title() or "Unknown"
    if label is None:
        row.note("source_unknown", "flag", "source", value, row.data["source"], "Not one of the five sources, so it ranks last")


def _clean_date(row, today, orders):
    value = row.raw.get("listed_date")
    row.data["listed_date"] = None
    if _blank(value):
        row.note("date_missing", "flag", "listed_date", "", None, "No listing date, so it cannot win on recency")
        return
    parsed, problem = parse_date(value, orders)
    if problem == "ambiguous":
        row.note("date_ambiguous", "flag", "listed_date", value, None, "Could be day-first or month-first, and the file doesn't settle it")
    elif problem:
        row.note("date_invalid", "flag", "listed_date", value, None, "Not a real date")
    elif parsed > today:
        row.note("date_future", "flag", "listed_date", value, None, "After the import date, so it cannot win on recency")
    else:
        row.data["listed_date"] = parsed.isoformat()
        if row.data["listed_date"] != value:
            row.note("date_format", "fixed", "listed_date", value, row.data["listed_date"], "Standard date format")
