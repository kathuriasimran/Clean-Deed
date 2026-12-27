"""CleanDeed web app. Routes only: the rules live in cleaner/, the pages in templates/."""
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import Depends, FastAPI, File, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, or_, select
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
app = FastAPI(title="CleanDeed", docs_url=None, redoc_url=None)
pages = Jinja2Templates(ROOT / "templates")


def show(value, name=""):
    """Format a value for people: money with $, sizes with commas, blanks as a dash."""
    if value is None or value == "":
        return "—"
    if name in ("list_price", "arv_estimate", "repair_estimate", "rent_estimate_monthly"):
        return f"${value:,}"
    return f"{value:,}" if name in ("sqft", "lot_sqft") else value


pages.env.filters.update(show=show, money=money, spread=spread)
pages.env.globals.update(LABELS=LABELS, KINDS=service.KINDS, SAMPLES=SAMPLES,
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
    return RedirectResponse(path + (f"?message={quote(message)}" if message else ""), 303)


def missing(request, db):
    return page(request, "message.html", db, 404, title="Nothing here", text="This page doesn't exist, or the demo data was reset.")


# ------------------------------------------------------------------ overview and imports
def overview(request, db, error=None, status=200):
    count = lambda *where: db.scalar(select(func.count(House.id)).where(House.status == "active", *where))
    return page(request, "overview.html", db, status, error=error, houses=count(), ready=count(House.held.is_(False)), held=count(House.held.is_(True)),
                imports=list(db.scalars(select(Import).order_by(Import.created_at.desc()).limit(20))),
                trend=service.source_trend(db), price_changes=service.price_changes(db))


@app.get("/")
def home(request: Request, db: Session = Depends(get_db)):
    return overview(request, db)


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


@app.get("/reviews")
def queue(request: Request, kind: str = "", db: Session = Depends(get_db)):
    reviews = sorted(db.scalars(select(Review).where(Review.status == "open")), key=lambda r: (ORDER[r.kind], r.created_at, r.id))
    counts = {k: sum(r.kind == k for r in reviews) for k in ORDER}
    shown = [r for r in reviews if r.kind == kind] if kind in ORDER else reviews
    names = {h.id: h.data for h in db.scalars(select(House).where(House.id.in_([r.house for r in shown])))}
    for r in shown:
        if r.house not in names:  # a conflict between brand-new records has no house yet
            names[r.house] = db.scalar(select(Record.data).where(Record.house == r.house).limit(1)) or {}
    done = list(db.scalars(select(Review).where(Review.status != "open", Review.decided_by != service.SYSTEM).order_by(Review.decided_at.desc()).limit(10)))
    return page(request, "reviews.html", db, reviews=shown, counts=counts, kind=kind, names=names, done=done, ai_record=service.ai_record(db))


@app.post("/reviews/accept-gaps")
def accept_gaps(form=Depends(form_data), db: Session = Depends(get_db)):
    count = service.accept_all_gaps(db, form.get("actor", ""))
    return go("/reviews", f"Saved: {count} missing details accepted as unknown.")


def review_page(request, db, review, error=None, form=None, status=200, found_zip=None):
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
    return page(request, "review.html", db, status, review=review, focus=focus, rows=rows, error=error, form=form or {}, found_zip=found_zip,
                suggestion_ai=service.suggestion_for(db, review), can_suggest=service.can_suggest(db, review), **context)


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
    return go("/reviews", f"Saved: {service.KINDS[done.kind].lower()}, {done.status}.")


@app.post("/reviews/{review_id}/suggest")
def review_suggest(request: Request, review_id: str, db: Session = Depends(get_db)):
    try:
        service.suggest(db, review_id)
    except (service.UserError, outside.Unavailable) as error:
        db.rollback()
        return go(f"/reviews/{review_id}", str(error))
    return go(f"/reviews/{review_id}")


@app.post("/reviews/{review_id}/zip")
def review_zip(request: Request, review_id: str, db: Session = Depends(get_db)):
    review = db.get(Review, review_id)
    if not review:
        return missing(request, db)
    try:
        found = service.find_zip(db, review)
    except (service.UserError, outside.Unavailable) as error:
        return review_page(request, db, review, str(error)) if review.status == "open" else go("/reviews", str(error))
    if not found:
        return review_page(request, db, review, "No match found. The address may be new, misspelled or not real. You can type the ZIP yourself.")
    return review_page(request, db, review, form={"zip": found[0]}, found_zip=found)


# ------------------------------------------------------------------ houses, export, rules
@app.get("/houses")
def houses(request: Request, q: str = "", db: Session = Depends(get_db)):
    found = list(db.scalars(select(House).where(House.status == "active")))
    words = q.lower().split()
    if words:
        found = [h for h in found if all(w in f"{h.id} {h.data['address']} {h.data['city']} {h.data['state']} {h.data['zip']}".lower() for w in words)]
    found.sort(key=lambda h: (h.data["state"], h.data["city"], h.data["address"]))
    used = dict(db.execute(select(Record.house, func.count()).where(Record.status == "used").group_by(Record.house)).all())
    return page(request, "houses.html", db, houses=found[:300], total=len(found), q=q, used=used)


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
