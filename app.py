"""CleanDeed web app. Routes only: the rules live in cleaner/, the pages in templates/."""
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

from fastapi import Depends, FastAPI, File, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import and_, case, func, not_, or_, select
from sqlalchemy.orm import Session

from cleaner import outside, rules, service
from cleaner.clean import PROPERTY_TYPES, STATUSES, BadFile, valid_range
from cleaner.match import LABELS, money, spread
from cleaner.models import House, Import, NoDatabase, Record, Review, make_sessions

ROOT = Path(__file__).parent
SAMPLES = {
    "1": ("messy-properties.csv", "The challenge file: 187 messy rows"),
    "2": ("week-2-update.csv", "A second week: price jumps, typos, half-written addresses and wrong ZIPs"),
}
QUESTIONS = {  # one plain sentence per kind of question
    "conflict": "Two or more records describe this house but don't match. Choose the right values.",
    "near": "These two addresses look almost the same. Is it one house, or two?",
    "price": "We couldn't trust this house's price, so it isn't in your download yet. What is the right price?",
    "zip": "This ZIP code seems to belong to another city. Is it right?",
    "gap": "Something is missing for this house. Type it if you know it.",
}
app = FastAPI(title="CleanDeed", docs_url=None, redoc_url=None)
pages = Jinja2Templates(ROOT / "templates")


def show(value, name=""):
    """Format a value for people: money with $, sizes with commas, blanks as a dash."""
    if value is None or value == "":
        return "—"
    if name in ("list_price", "arv_estimate", "repair_estimate", "rent_estimate_monthly"):
        return f"${value:,}"
    return f"{value:,}" if name in ("sqft", "lot_sqft") else value


pages.env.filters.update(in_short=service.in_short, show=show, money=money, spread=spread)
pages.env.globals.update(LABELS=LABELS, KINDS=service.KINDS, SAMPLES=SAMPLES,
                         blanks=service.blanks, QUESTIONS=QUESTIONS,
                         TYPES=sorted(set(PROPERTY_TYPES.values())), STATUSES=sorted(set(STATUSES.values())), ai_enabled=outside.ai_enabled, valid_range=valid_range)
_sessions = None


def get_db():
    global _sessions
    if _sessions is None:
        _sessions = make_sessions()
    with _sessions() as db:
        yield db


async def form_data(request: Request):
    return await request.form()


@app.middleware("http")
async def same_site_posts_only(request: Request, call_next):
    """Another website must not be able to submit our forms from a visitor's browser."""
    origin = request.headers.get("origin")
    if request.method == "POST" and origin:
        hosts = {request.headers.get("host"), request.headers.get("x-forwarded-host")}
        if urlsplit(origin).netloc not in hosts:
            return PlainTextResponse("This form was sent from another site.", 403)
    return await call_next(request)


@app.exception_handler(NoDatabase)
def no_database(request, error):
    return HTMLResponse("<h1>No database connected</h1><p>Set DATABASE_URL to a Postgres address and redeploy.</p>", 503)


def page(request, name, db: Session, status=200, **values):
    waiting = db.scalar(select(func.count(Review.id)).where(Review.status == "open"))
    return pages.TemplateResponse(request, name, {"waiting": waiting, "message": request.query_params.get("message"), **values}, status_code=status)


def go(path, message=""):
    join = "&" if "?" in path else "?"
    return RedirectResponse(path + (f"{join}message={quote(message)}" if message else ""), 303)


def missing(request, db):
    return page(request, "message.html", db, 404, title="Nothing here", text="This page doesn't exist, or the demo data was reset.")


# ------------------------------------------------------------------ overview and imports
def cities(db, limit=16):
    """One building per city, most held-back houses first. Counted by the database, so it works for any number of houses."""
    city, state = House.data["city"].as_string(), House.data["state"].as_string()
    held = func.sum(case((House.held.is_(True), 1), else_=0))
    rows = db.execute(select(city, state, func.count(), held).where(House.status == "active").group_by(city, state)
                      .order_by(held.desc(), func.count().desc(), city)).all()
    found = []
    for name, st, total, waiting in rows[:limit]:
        lit = (12 * (total - waiting)) // total  # rounds down: one waiting house always leaves a window dark
        find = urlencode({"q": f"{name} {st}", **({"held": 1} if waiting else {})})
        found.append({"name": name, "state": st, "total": total, "held": waiting, "lit": lit, "url": f"/houses?{find}"})
    return found, len(rows)


def overview(request, db, error=None, status=200, prices=""):
    count = lambda *where: db.scalar(select(func.count(House.id)).where(House.status == "active", *where))
    return page(request, "overview.html", db, status, error=error, street=cities(db), houses=count(), ready=count(House.held.is_(False)), held=count(House.held.is_(True)),
                imports=list(db.scalars(select(Import).order_by(Import.created_at.desc()).limit(20))),
                trend=service.source_trend(db), price_changes=service.price_changes(db, 500 if prices == "all" else 6), all_prices=prices == "all")


@app.get("/")
def home(request: Request, prices: str = "", db: Session = Depends(get_db)):
    return overview(request, db, prices=prices)


def _import(request, db, name, content):
    try:
        batch = service.import_file(db, name, content)
    except service.AlreadyImported as error:
        db.rollback()
        return go(f"/imports/{error.import_id}", "This exact file was already imported, so nothing changed.")
    except (BadFile, service.UserError) as error:
        db.rollback()
        return overview(request, db, str(error), 422)
    return go(f"/imports/{batch.id}")


@app.post("/imports")
def upload(request: Request, file: UploadFile = File(...), db: Session = Depends(get_db)):
    return _import(request, db, file.filename or "upload.csv", file.file.read(rules.MAX_BYTES + 1))


@app.post("/samples/{number}")
def sample(request: Request, number: str, db: Session = Depends(get_db)):
    if number not in SAMPLES:
        return missing(request, db)
    name = SAMPLES[number][0]
    return _import(request, db, name, (ROOT / "samples" / name).read_bytes())


@app.get("/imports/{import_id}")
def import_page(request: Request, import_id: str, db: Session = Depends(get_db)):
    batch = db.get(Import, import_id)
    if not batch:
        return missing(request, db)
    return page(request, "import.html", db, batch=batch, report=service.import_report(db, batch),
                trend=[t for t in service.source_trend(db) if t["source"] in batch.source_scores])


@app.post("/imports/{import_id}/release")
def release(request: Request, import_id: str, form=Depends(form_data), db: Session = Depends(get_db)):
    try:
        service.release_import(db, import_id, form.get("actor") or "Reviewer", form.get("decision") == "accept")
    except service.UserError as error:
        db.rollback()
        return go(f"/imports/{import_id}", str(error))
    return go(f"/imports/{import_id}", "Done. Your decision is in the history.")


# ------------------------------------------------------------------ review queue
ORDER = {"conflict": 0, "near": 1, "price": 2, "zip": 3, "gap": 4}


RANK = case(ORDER, value=Review.kind)
PAGE = 50


def open_questions(db, file="", kind=""):
    """The open questions a person is working through, as a query, plus the import they came from."""
    batch = db.get(Import, file) if file else None
    wanted = [Review.status == "open"] + ([service.raised_by(db, batch)] if batch else []) + ([Review.kind == kind] if kind in ORDER else [])
    return wanted, batch


def queue_place(request, db, review):
    """Where this question sits in the list the person is working through, and which one comes next."""
    kind, file = request.query_params.get("kind", ""), request.query_params.get("file", "")
    wanted, batch = open_questions(db, file, kind)
    query = urlencode({k: v for k, v in (("kind", kind if kind in ORDER else ""), ("file", batch.id if batch else "")) if v})
    query = f"?{query}" if query else ""
    rank = ORDER[review.kind]
    later = or_(RANK > rank, and_(RANK == rank, or_(Review.created_at > review.created_at, and_(Review.created_at == review.created_at, Review.id > review.id))))
    others = select(Review.id).where(*wanted, Review.id != review.id).order_by(RANK, Review.created_at, Review.id).limit(1)
    following = db.scalar(others.where(later)) or db.scalar(others)
    count = lambda *more: db.scalar(select(func.count(Review.id)).where(*wanted, *more))
    return {"query": query, "total": count(), "number": count(Review.id != review.id, not_(later)) + 1,
            "next_url": f"/reviews/{following}{query}" if following else None}


def paging(request, number, total, size):
    """Previous and next links that keep the filters."""
    link = lambda n: "?" + urlencode({**{k: v for k, v in request.query_params.items() if k != "message"}, "page": n})
    last = max(1, -(-total // size))
    return {"number": number, "last": last, "previous": link(number - 1) if number > 1 else None, "next": link(number + 1) if number < last else None}


@app.get("/reviews")
def queue(request: Request, kind: str = "", file: str = "", page_: int = Query(1, alias="page", ge=1), db: Session = Depends(get_db)):
    every, batch = open_questions(db, file)
    found = dict(db.execute(select(Review.kind, func.count()).where(*every).group_by(Review.kind)).all())
    counts = {k: found.get(k, 0) for k in ORDER}
    wanted, _ = open_questions(db, file, kind)
    total = counts[kind] if kind in ORDER else sum(counts.values())
    page_ = min(page_, max(1, -(-total // PAGE)))
    shown = list(db.scalars(select(Review).where(*wanted).order_by(RANK, Review.created_at, Review.id).offset((page_ - 1) * PAGE).limit(PAGE)))
    names = {h.id: h.data for h in db.scalars(select(House).where(House.id.in_([r.house for r in shown])))}
    for r in shown:
        if r.house not in names:  # a conflict between brand-new records has no house yet
            names[r.house] = db.scalar(select(Record.data).where(Record.house == r.house).limit(1)) or {}
    done = list(db.scalars(select(Review).where(Review.status != "open", Review.decided_by != service.SYSTEM).order_by(Review.decided_at.desc()).limit(10)))
    advice, ask_about = service.advice_for(db, shown)
    return page(request, "reviews.html", db, advice=advice, ask_about=ask_about, batch_size=rules.AI_BATCH, reviews=shown, counts=counts, kind=kind, batch=batch, names=names, done=done,
                ai_record=service.ai_record(db), paging=paging(request, page_, total, PAGE))


@app.post("/reviews/accept-gaps")
def accept_gaps(form=Depends(form_data), db: Session = Depends(get_db)):
    count = service.accept_all_gaps(db, form.get("actor", ""))
    return go("/reviews", f"Saved: {count} missing details accepted as unknown.")


def review_page(request, db, review, error=None, form=None, status=200):
    context = service.review_context(db, review)
    fields = service.EDITABLE
    if review.kind == "price":
        focus = ["list_price"]
    elif review.kind in ("gap", "zip"):
        focus = [r["field"] for r in review.reasons]
    else:
        focus = list(dict.fromkeys(r["field"] for r in review.reasons))
    rows = [(f, len({str(c[1].get(f)) for c in context["columns"] if c[1].get(f) is not None}) > 1) for f in fields]
    rows.sort(key=lambda r: not r[1])  # disagreements first
    return page(request, "review.html", db, status, review=review, focus=focus, rows=rows, error=error, form=form or {},
                suggestion_ai=service.suggestion_for(db, review), can_suggest=service.can_suggest(db, review),
                **queue_place(request, db, review), **context)


@app.get("/reviews/{review_id}")
def review_one(request: Request, review_id: str, db: Session = Depends(get_db)):
    review = db.get(Review, review_id)
    if not review:
        return missing(request, db)
    if review.status != "open":
        return page(request, "message.html", db, title="Already decided", link=f"/houses/{review.house}",
                    text=f"{review.decided_by} marked this as {review.status}. The house page shows what changed.")
    return review_page(request, db, review)


@app.post("/reviews/{review_id}")
def review_decide(request: Request, review_id: str, form=Depends(form_data), db: Session = Depends(get_db)):
    try:
        done = service.decide(db, review_id, form.get("decision", ""), form.get("actor", ""), form,
                              form.getlist("use") if "has_use" in form else None)
    except service.UserError as error:
        db.rollback()
        review = db.get(Review, review_id)
        if review and review.status == "open":
            return review_page(request, db, review, str(error), form, 422)
        return go("/reviews", str(error))
    house, turned_down = db.get(House, done.house), done.status == "rejected"
    if form.get("decision") == "unknown":
        said = f"Saved. {house.data['address']} stays in your data, with the blank left as unknown."
    elif turned_down and done.kind in ("price", "zip", "gap"):
        said = f"{house.data['address']} was removed. To put it back, open Houses and choose Removed."
    elif turned_down:
        said = "Saved. They stay two houses." if done.kind == "near" else "Saved. None of those records will be used."
    else:
        said = f"{'Merged into one house' if done.kind == 'near' else 'Saved'}: {house.data['address']}."
    following = queue_place(request, db, done)["next_url"]
    return go(following or "/reviews", said + (" Here is the next question." if following else " That was the last question in this list."))


@app.post("/reviews/{review_id}/suggest")
def review_suggest(request: Request, review_id: str, db: Session = Depends(get_db)):
    where = f"?{request.url.query}" if request.url.query else ""
    try:
        service.suggest(db, review_id)
    except (service.UserError, outside.Unavailable) as error:
        db.rollback()
        return go(str(request.url.path).removesuffix("/suggest") + where, str(error))
    return go(f"/reviews/{review_id}{where}")


@app.post("/reviews/{review_id}/hint")
def review_hint(review_id: str, db: Session = Depends(get_db)) -> dict:
    """The same suggestion for the review list, which asks one question at a time and shows each answer as it comes."""
    try:
        saved = service.suggest(db, review_id)
    except (service.UserError, outside.Unavailable) as error:
        db.rollback()
        return {"message": str(error)}
    return {"hint": service.in_short(saved)}


@app.post("/reviews/{review_id}/zip")
def review_zip(review_id: str, db: Session = Depends(get_db)) -> dict:
    """Called by the review page when it opens. Suggests a ZIP and changes nothing."""
    review = db.get(Review, review_id)
    if not review:
        return {"message": "This review doesn't exist."}
    try:
        found = service.find_zip(db, review)
    except (service.UserError, outside.Unavailable) as error:
        return {"message": str(error)}
    if not found:
        return {"message": "No ZIP suggestion: the address may be new, misspelled or not real. You can type the ZIP yourself."}
    return {"zip": found[0], "matched": found[1]}


# ------------------------------------------------------------------ houses, export, rules
@app.get("/houses")
def houses(request: Request, q: str = "", removed: bool = False, held: bool = False, page_: int = Query(1, alias="page", ge=1), db: Session = Depends(get_db)):
    text = lambda name: func.lower(func.coalesce(House.data[name].as_string(), ""))
    row = func.lower(House.id) + " " + text("address") + " " + text("city") + " " + text("state") + " " + text("zip")
    wanted = [House.status == ("rejected" if removed else "active")] + ([House.held.is_(True)] if held and not removed else [])
    wanted += [row.contains(w, autoescape=True) for w in q.lower().split()]
    count = lambda *where: db.scalar(select(func.count(House.id)).where(*where))
    total = count(*wanted)
    page_ = min(page_, max(1, -(-total // PAGE)))
    found = list(db.scalars(select(House).where(*wanted).order_by(text("state"), text("city"), text("address"), House.id).offset((page_ - 1) * PAGE).limit(PAGE)))
    used = dict(db.execute(select(Record.house, func.count()).where(Record.status == "used", Record.house.in_([h.id for h in found])).group_by(Record.house)).all())
    return page(request, "houses.html", db, houses=found, total=total, q=q, used=used, removed=removed, held=held and not removed,
                gone=count(House.status == "rejected"), waiting_houses=count(House.status == "active", House.held.is_(True)), paging=paging(request, page_, total, PAGE))


@app.get("/houses/{house_id}")
def house_page(request: Request, house_id: str, db: Session = Depends(get_db)):
    house = db.get(House, house_id)
    if not house:
        return missing(request, db)
    records = list(db.scalars(select(Record).where(Record.house == house_id).order_by(Record.import_id, Record.row_number)))
    imports = {i.id: i for i in db.scalars(select(Import).where(Import.id.in_({r.import_id for r in records})))}
    open_ = list(db.scalars(select(Review).where(Review.status == "open", or_(Review.house == house_id, Review.other_house == house_id))))
    return page(request, "house.html", db, house=house, records=records, imports=imports, open=open_, history=service.history(db, house), columns=rules.EXPORT_COLUMNS)


def edit_page(request, db, house, error=None, form=None, status=200):
    return page(request, "edit.html", db, status, house=house, suggestion=house.data, fields=service.EDITABLE, error=error, form=form or {})


@app.get("/houses/{house_id}/edit")
def edit_form(request: Request, house_id: str, db: Session = Depends(get_db)):
    house = db.get(House, house_id)
    return edit_page(request, db, house) if house and house.status == "active" else missing(request, db)


@app.post("/houses/{house_id}/edit")
def edit_save(request: Request, house_id: str, form=Depends(form_data), db: Session = Depends(get_db)):
    try:
        service.edit_house(db, house_id, form.get("actor", ""), form, form.get("note", ""))
    except service.UserError as error:
        db.rollback()
        house = db.get(House, house_id)
        return edit_page(request, db, house, str(error), form, 422) if house and house.status == "active" else missing(request, db)
    return go(f"/houses/{house_id}", "Saved. Your change is in the history.")


@app.post("/houses/{house_id}/restore")
def restore(house_id: str, form=Depends(form_data), db: Session = Depends(get_db)):
    try:
        house = service.restore_house(db, house_id, form.get("actor", ""))
    except service.UserError as error:
        db.rollback()
        return go(f"/houses/{house_id}", str(error))
    return go(f"/houses/{house_id}", "The house is back." + (" It has a question for you, so it isn't in the download yet." if house.held else ""))


@app.get("/export.csv")
def export(db: Session = Depends(get_db)):
    return Response(service.export_csv(db), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="clean-properties.csv"'})


@app.get("/rules")
def rules_page(request: Request, db: Session = Depends(get_db)):
    return page(request, "rules.html", db, rules=rules)


@app.post("/reset")
def reset(db: Session = Depends(get_db)):
    service.reset(db)
    return go("/", "Demo data cleared.")
