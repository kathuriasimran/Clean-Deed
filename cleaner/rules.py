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
PRICE_TOLERANCE = 0.15   # list_price and arv_estimate may differ by up to 15%
STREET_SIMILARITY = 85   # same house number + street name this similar (but not equal) -> human

# --- What is impossible (invalid) versus just odd (suspicious)? ----------------------
# Outside these limits the value is thrown away and treated as missing.
VALID_RANGE = {
    "beds": (0, 20),
    "baths": (0, 20),
    "sqft": (300, 15_000),
    "year_built": (1800, 2100),
    "lot_sqft": (300, 5_000_000),
    "list_price": (10_000, 100_000_000),
    "arv_estimate": (10_000, 100_000_000),
    "repair_estimate": (0, 5_000_000),
    "rent_estimate_monthly": (100, 50_000),
    "days_listed": (0, 5_000),
}
# A possible price that is far from the after-repair value is kept, but a human must confirm it.
SUSPICIOUS_PRICE_TO_ARV = (0.20, 2.0)
# Homes above this price exist, but so do filler values like 9,999,999.
# A higher price is believed only when the after-repair value supports it.
HIGH_PRICE = 5_000_000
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

# First three ZIP digits per state, for the states in the data. Other states are not checked.
ZIP_PREFIXES = {
    "TX": [(750, 799), (885, 885)], "GA": [(300, 319), (398, 399)], "MO": [(630, 658)],
    "TN": [(370, 385)], "IN": [(460, 479)],
}
