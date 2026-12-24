import os
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
from cleaner import service  # noqa: E402
from cleaner.models import make_sessions  # noqa: E402

TODAY = date(2026, 12, 23)
HEADER = ("address,city,state,zip,property_type,beds,baths,sqft,year_built,lot_sqft,list_price,arv_estimate,"
          "repair_estimate,rent_estimate_monthly,days_listed,status,source,listed_date").split(",")
BASE = dict(address="1525 Hickory Ln", city="Fort Worth", state="TX", zip="76114", property_type="Single Family", beds="2",
            baths="3", sqft="1976", year_built="1986", lot_sqft="5535", list_price="156000", arv_estimate="254000",
            repair_estimate="25000", rent_estimate_monthly="2660", days_listed="28", status="Active",
            source="Partner Feed", listed_date="2026-06-01")


def to_csv(*rows) -> bytes:
    lines = [",".join(HEADER)] + [",".join(f'"{ {**BASE, **r}[h] }"' for h in HEADER) for r in rows]
    return "\n".join(lines).encode()


@pytest.fixture
def db(tmp_path):
    """SQLite by default. Set TEST_DATABASE_URL to run the same tests on Postgres."""
    sessions = make_sessions(os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{tmp_path}/test.db")
    with sessions() as session:
        service.reset(session)
        yield session


@pytest.fixture
def load(db):
    def _load(*rows, name="test.csv"):
        return service.import_file(db, name, to_csv(*rows), TODAY)
    return _load
