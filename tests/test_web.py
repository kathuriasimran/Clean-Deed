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
            form = {"decision": "unknown" if review.kind == "gap" else "approve", "actor": "Tester"} | ({"list_price": "150000"} if review.kind == "price" else {})
            assert client.post(f"/reviews/{review.id}", data=form).status_code == 200
    assert "Nothing waiting" in client.get("/reviews").text
    assert len(client.get("/export.csv").text.splitlines()) == 1 + 128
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


def test_saving_opens_the_next_question_in_the_same_list(client):
    client.post("/samples/1")
    home = client.post("/samples/2").text
    file = home.split("/reviews?file=")[1].split('"')[0]
    page, seen = client.get(f"/reviews?kind=near&file={file}").text, []
    url = page.split('class="row" href="')[1].split('"')[0].replace("&amp;", "&")
    for number in range(2):
        page = client.get(url).text
        assert f"Question 1 of {2 - number}" in page
        seen.append(url)
        answer = client.post(url, data={"decision": "reject", "actor": "S"})
        url = str(answer.url.copy_remove_param("message"))
    assert len(set(seen)) == 2 and "last question in this list" in answer.text


def test_lists_and_city_view_work_at_any_size(client):
    rows = [{"address": f"{n} Oak St", "city": "Dallas" if n % 2 else "Austin", "zip": "", "year_built": str(1900 + n % 120), "lot_sqft": str(4000 + n * 60)} for n in range(1, 121)]
    upload(client, to_csv(*rows, {"address": "500 Elm St", "city": "Austin", "zip": "", "list_price": ""}))
    home = client.get("/").text
    assert home.index("Austin, TX") < home.index("Dallas, TX") and "1 held" in home and "61 houses" in home  # the city that needs help is first
    assert "500 Elm St" in client.get("/houses?q=austin+tx&held=1").text
    for path, link in (("/houses?q=oak", "/houses/"), ("/reviews?kind=gap", 'class="row" href="/reviews/')):
        found = [part.split('"')[0] for n in (1, 2, 3) for part in client.get(f"{path}&page={n}").text.split(link)[1:]]
        assert len(found) >= 120 and len(set(found)) == len(found)  # every row once, none skipped
    last = client.get("/reviews?kind=gap&page=99").text
    assert "Page 3 of 3" in last and "Next ›" not in last and "kind=gap&amp;page=2" in last


def test_recent_files_are_listed_under_the_upload_box(client):
    assert "Recent files" not in client.get("/").text
    for n in range(4):
        client.post("/imports", files={"file": (f"file-{n}.csv", to_csv({"address": f"{n + 1} Oak St"}), "text/csv")})
    top = client.get("/").text.split("Recent files:")[1].split("</section>")[0]
    assert top.index("file-3.csv") < top.index("file-2.csv") < top.index("file-1.csv")
    assert "file-0.csv" not in top and "See all" in top
