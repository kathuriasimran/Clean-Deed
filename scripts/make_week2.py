"""Write samples/week-2-update.csv: synthetic rows chosen to trigger the rules week 1 never does."""
import csv
from pathlib import Path

ROOT = Path(__file__).parent.parent
HEADER = ("record_id,id,address,city,state,zip,property_type,beds,baths,sqft,year_built,lot_sqft,list_price,"
          "arv_estimate,repair_estimate,rent_estimate_monthly,days_listed,status,source,listed_date").split(",")
ROWS = [
    # Same house, price up 54%: must go to a person, not overwrite week 1.
    "W001,P001,1525 Hickory Ln,Fort Worth,TX,76114,Single Family,2,3,1976,1986,5535,240000,254000,25000,2660,35,Active,Partner Feed,2026-12-14",
    # Street-name typo of the same house.
    "W002,P009,1264 Wilow Blvd,Indianapolis,IN,46217,Single Family,2,1.5,1770,1963,5104,187000,313000,21000,2220,12,Active,agent spreadsheet,2026-12-15",
    # Beds and type contradict.
    "W003,P017,2245 Sycamore Blvd,Kansas City,MO,64148,Single Family,2,2.5,3165,1995,9180,166000,273000,20000,2000,17,Active,manual entry,2026-12-15",
    # Small price drop: merges by itself and the newer price wins.
    "W004,P010,8936 Ash Boulevard,Houston,TX,77098,Single Family,3,3,2796,1976,9107,\"$249,000\",275000,41000,1940,59,Active,agent spreadsheet,2026-12-16",
    # Supplies a ZIP and beds that week 1 may lack.
    "W005,P008,8302 Ash Ave,Memphis,TN,38174,Single Family,2,2,2630,1975,8889,240000,372000,41000,2720,89,Pending,county_records,2026-12-12",
    # Possible price, but a dropped zero makes it suspicious.
    "W006,P201,418 Larkspur Ln,Dallas,TX,75214,Single Family,3,2,1640,1988,6900,18500,262000,31000,2050,4,New,Partner Feed,2026-12-17",
    # New, clean houses.
    "W007,P202,77 Cottonwood Ct,Memphis,TN,38104,Duplex,4,2,2210,1962,7400,142000,221000,30000,1980,3,New,county_records,2026-12-18",
    "W008,P203,3310 Alder St Unit 2,Atlanta,GA,30312,Townhouse,3,2.5,1580,2004,2100,265000,338000,22000,2350,6,New,agent spreadsheet,2026-12-17",
    "W009,P203,3310 Alder St Unit 3,Atlanta,GA,30312,Townhouse,3,2.5,1580,2004,2100,268000,338000,22000,2350,6,New,agent spreadsheet,2026-12-17",
    # No house number: cannot be tied to a house.
    "W010,P204,Larkspur Lane,Dallas,TX,75214,Single Family,3,2,1500,1990,6000,175000,240000,20000,1900,9,New,manual entry,2026-12-13",
]
with open(ROOT / "tests/clean-reference.csv") as source:
    known = {r["id"]: r for r in csv.DictReader(source)}
# Twelve week-1 houses refreshed by the partner feed: 2% cheaper, a week older. Enough rows to show a trend.
for n, pid in enumerate(["P003", "P004", "P005", "P006", "P007", "P012", "P013", "P014", "P015", "P016", "P018", "P019"], start=11):
    r = known[pid] | {"record_id": f"W{n:03}", "source": "Partner Feed", "listed_date": "2026-12-15"}
    r["list_price"] = round(float(r["list_price"]) * .98)
    r["days_listed"] = int(r["days_listed"]) + 7
    if pid == "P014":
        r["zip"] = ""
    ROWS.append(",".join(str(r[c]) for c in HEADER))
with open(ROOT / "samples/week-2-update.csv", "w", newline="") as out:
    csv.writer(out, lineterminator="\n").writerow(HEADER)
    out.write("\n".join(ROWS) + "\n")
