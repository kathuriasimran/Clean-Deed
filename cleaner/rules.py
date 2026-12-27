"""Every number and ranking that decides what happens to a record.

Change a rule here and it changes in the product, in the tests and on the /rules page.
"""

# The 18 columns of the clean reference file, in export order.
EXPORT_COLUMNS = [
    "id", "address", "city", "state", "zip", "property_type", "beds", "baths", "sqft",
    "year_built", "lot_sqft", "list_price", "arv_estimate", "repair_estimate",
    "rent_estimate_monthly", "days_listed", "status", "source",
]

# --- When may two records merge without a human? -----------------------------------
SIZE_TOLERANCE = 0.05    # sqft and lot_sqft may differ by up to 5%
YEAR_TOLERANCE = 1       # year_built may differ by one year
PRICE_TOLERANCE = 0.15   # list_price and arv_estimate may differ by up to 15%, about double a normal price cut
RENT_TOLERANCE = 0.25    # rent is a rough estimate, so it gets more room
SPREAD_DROP = 0.5        # money left over (ARV - price - repairs): ask if it halves, or turns from gain to loss
STREET_SIMILARITY = 85   # same house number + street name this similar (but not equal) -> human

# --- What is impossible (invalid) versus just odd (suspicious)? ----------------------
# Outside these limits the value is thrown away and treated as missing.
# The limits are wide because real homes vary. Extreme prices and sizes are also compared with the house itself, below.
VALID_RANGE = {
    "beds": (0, 20),
    "baths": (0, 20),
    "sqft": (100, 200_000),
    "year_built": (1800, None),  # the upper limit is NEW_BUILD_YEARS after today
    "lot_sqft": (300, 5_000_000),
    "list_price": (1_000, 100_000_000),
    "arv_estimate": (10_000, 100_000_000),
    "repair_estimate": (0, 5_000_000),
    "rent_estimate_monthly": (100, 50_000),
    "days_listed": (0, 5_000),
}
# A possible price that is far from the after-repair value is kept, but a human must confirm it.
SUSPICIOUS_PRICE_TO_ARV = (0.20, 2.0)
# Very cheap and very expensive homes exist, but so do typing mistakes and filler values like 9,999,999.
# Outside these two prices, a price is believed only when the after-repair value supports it.
LOW_PRICE, HIGH_PRICE = 10_000, 5_000_000
# Below SMALL_HOME a size is believed only with 0 or 1 bedroom. Above LARGE_HOME, only if it fits on the lot.
SMALL_HOME, LARGE_HOME = 300, 15_000
NEW_BUILD_YEARS = 2
# Limits filter files; people decide. A reviewer may go beyond them, within bounds that catch typing slips.
REVIEWER_PRICE_RANGE = (1_000, 1_000_000_000)

# --- Which source wins? ----------------------------------------------------------------
SOURCES = {
    "county records": "County Records", "county": "County Records",
    "legacy": "Legacy System", "legacy system": "Legacy System",
    "partner feed": "Partner Feed", "partner": "Partner Feed",
    "agent spreadsheet": "Agent Listing", "agent listing": "Agent Listing", "agent": "Agent Listing",
    "manual entry": "Manual Entry", "manual": "Manual Entry",
}
PHYSICAL_FIELDS = ["address", "zip", "property_type", "beds", "baths", "sqft", "year_built", "lot_sqft"]
PHYSICAL_PRIORITY = ["County Records", "Legacy System", "Partner Feed", "Agent Listing", "Manual Entry"]
MARKET_FIELDS = ["list_price", "arv_estimate", "repair_estimate", "rent_estimate_monthly", "days_listed", "status"]
MARKET_PRIORITY = ["Agent Listing", "Partner Feed", "Manual Entry", "Legacy System", "County Records"]

# --- Protecting good data from a bad file -----------------------------------------------
# If more than this share of rows is rejected or has no usable price, the import is held.
HOLD_IMPORT_ABOVE = 0.30
MIN_ROWS_FOR_TREND = 10  # below this, one bad row swings the score too much to call a source better or worse
MAX_ROWS = 5_000
MAX_BYTES = 4_000_000

# Fields a house can be exported without, but which a human is asked to fill.
GAP_FIELDS = ["zip", "property_type", "beds", "baths", "sqft"]
LAND_HAS_NO = ["beds", "baths", "sqft"]  # never asked for when the property is land

# A ZIP is doubted when its first three digits belong to another city in the same state.
# This is learned from the houses we have, and needs this many in each of the two cities.
ZIP_AREA_MIN_HOUSES = 5

# --- Outside help ------------------------------------------------------------------------
AI_MODEL = "claude-haiku-5-5"  # set AI_MODEL in the environment to use another one
GEMINI_MODEL = "gemini-3.5-flash-lite"  # used when the key is a Gemini key: free, with a higher daily limit than the larger Flash models
AI_BATCH = 10  # how many questions one click on the review list may ask about
AI_DAILY_LIMIT = 100           # the site has no login, so this caps what a stranger can spend

# First three ZIP digits per state (USPS prefixes).
ZIP_PREFIXES = {
    "AL": [(350, 369)], "AK": [(995, 999)], "AZ": [(850, 865)], "AR": [(716, 729)], "CA": [(900, 961)],
    "CO": [(800, 816)], "CT": [(60, 69)], "DE": [(197, 199)], "DC": [(200, 205), (569, 569)], "FL": [(320, 349)],
    "GA": [(300, 319), (398, 399)], "HI": [(967, 968)], "ID": [(832, 838)], "IL": [(600, 629)], "IN": [(460, 479)],
    "IA": [(500, 528)], "KS": [(660, 679)], "KY": [(400, 427)], "LA": [(700, 714)], "ME": [(39, 49)],
    "MD": [(206, 219)], "MA": [(10, 27), (55, 55)], "MI": [(480, 499)], "MN": [(550, 567)], "MS": [(386, 397)],
    "MO": [(630, 658)], "MT": [(590, 599)], "NE": [(680, 693)], "NV": [(889, 898)], "NH": [(30, 38)],
    "NJ": [(70, 89)], "NM": [(870, 884)], "NY": [(5, 5), (63, 63), (100, 149)], "NC": [(270, 289)], "ND": [(580, 588)],
    "OH": [(430, 459)], "OK": [(730, 732), (734, 749)], "OR": [(970, 979)], "PA": [(150, 196)], "RI": [(28, 29)],
    "SC": [(290, 299)], "SD": [(570, 577)], "TN": [(370, 385)], "TX": [(733, 733), (750, 799), (885, 885)],
    "UT": [(840, 847)], "VT": [(50, 59)], "VA": [(201, 201), (220, 246)], "WA": [(980, 994)], "WV": [(247, 268)],
    "WI": [(530, 549)], "WY": [(820, 831), (834, 834)],
}
