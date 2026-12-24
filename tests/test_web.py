import pytest
from conftest import ROOT, to_csv
from fastapi.testclient import TestClient

import app as web


@pytest.fixture
def client(db):
    web.app.dependency_overrides[web.get_db] = lambda: db
    yield TestClient(web.app)
    web.app.dependency_overrides.clear()


def upload(client, content, name="f.csv"):
    return client.post("/imports", files={"file": (name, content, "text/csv")})


def test_whole_flow_through_the_browser_routes(client):
    page = upload(client, (ROOT / "samples/messy-properties.csv").read_bytes())
    assert page.status_code == 200 and "187 rows arrived and describe 120 houses" in page.text
    client.post("/samples/2")
    for path in ("/", "/reviews", "/reviews?kind=near", "/houses", "/houses?q=hickory", "/rules"):
        assert client.get(path).status_code == 200, path
    from cleaner.models import House, Review
    from sqlalchemy import select
    db = web.app.dependency_overrides[web.get_db]()
    # Open and decide every review, then check every house page.
    for review in list(db.scalars(select(Review).where(Review.status == "open"))):
        page = client.get(f"/reviews/{review.id}")
        assert page.status_code == 200
        if db.get(Review, review.id).status == "open":
            form = {"decision": "approve", "actor": "Tester"} | ({"list_price": "150000"} if review.kind == "price" else {})
            assert client.post(f"/reviews/{review.id}", data=form).status_code == 200
    assert "Nothing waiting" in client.get("/reviews").text
    assert len(client.get("/export.csv").text.splitlines()) == 1 + 124
    for house in db.scalars(select(House)):
        assert client.get(f"/houses/{house.id}").status_code == 200


def test_errors_are_shown_not_thrown(client):
    assert "missing these columns" in upload(client, b"a,b\n1,2").text
    assert client.get("/reviews/nope").status_code == 404
    assert client.get("/houses/nope").status_code == 404
    assert client.post("/samples/9").status_code == 404


def test_uploaded_text_cannot_inject_html(client):
    upload(client, to_csv({"source": "<script>alert(1)</script>"}), "<b>x</b>.csv")
    assert "<script>alert(1)" not in client.get("/").text and "<b>x</b>" not in client.get("/").text


def test_forms_from_other_sites_are_refused(client):
    assert client.post("/reset", headers={"origin": "https://evil.example"}).status_code == 403
    assert client.post("/reset", headers={"origin": "http://testserver"}).status_code == 200
