"""Database tables. SQLite on a laptop, Postgres when DATABASE_URL is set."""
import hashlib
import os
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import NullPool


class Base(DeclarativeBase):
    type_annotation_map = {dict: JSON, list: JSON}


def now() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def house_id(key: str) -> str:
    """Same address in, same ID out, on every import. Incoming IDs are never trusted."""
    return "H" + hashlib.sha256(key.encode()).hexdigest()[:9].upper()


class Import(Base):
    __tablename__ = "imports"
    id: Mapped[str] = mapped_column(String(12), primary_key=True, default=new_id)
    filename: Mapped[str] = mapped_column(String(200))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    status: Mapped[str] = mapped_column(String(12))  # done | held | discarded
    note: Mapped[str] = mapped_column(Text, default="")
    rows: Mapped[int] = mapped_column(Integer)
    score: Mapped[float] = mapped_column(Float)
    source_scores: Mapped[dict]  # {source: {"rows": n, "good": n}}


class Record(Base):
    """One incoming row, kept forever exactly as it arrived (raw) next to its cleaned form."""
    __tablename__ = "records"
    id: Mapped[str] = mapped_column(String(12), primary_key=True, default=new_id)
    import_id: Mapped[str] = mapped_column(ForeignKey("imports.id"), index=True)
    row_number: Mapped[int] = mapped_column(Integer)
    raw: Mapped[dict]
    data: Mapped[dict]
    issues: Mapped[list]
    house: Mapped[str | None] = mapped_column(String(10), index=True)
    status: Mapped[str] = mapped_column(String(10))  # waiting | used | review | rejected


class House(Base):
    """The golden record: one row per real house."""
    __tablename__ = "houses"
    id: Mapped[str] = mapped_column(String(10), primary_key=True)
    key: Mapped[str] = mapped_column(String(300), unique=True)
    block: Mapped[str] = mapped_column(String(200), index=True)  # number|city|state, for near-duplicate search
    data: Mapped[dict]
    overrides: Mapped[dict] = mapped_column(default=dict)  # values a human set; these always win
    accepted_gaps: Mapped[list] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active | merged | rejected
    merged_into: Mapped[str | None] = mapped_column(String(10))
    held: Mapped[bool] = mapped_column(Boolean, default=False)  # True keeps it out of the export
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class Review(Base):
    __tablename__ = "reviews"
    id: Mapped[str] = mapped_column(String(12), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(10))  # conflict | near | price | gap
    house: Mapped[str] = mapped_column(String(10), index=True)
    other_house: Mapped[str | None] = mapped_column(String(10), index=True)
    reasons: Mapped[list]
    status: Mapped[str] = mapped_column(String(10), default="open", index=True)  # open|approved|edited|rejected|resolved
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[str | None] = mapped_column(String(80))


class Suggestion(Base):
    """What the AI advised on a review, and whether the person agreed. One per version of the question."""
    __tablename__ = "suggestions"
    id: Mapped[str] = mapped_column(String(12), primary_key=True, default=new_id)
    review_id: Mapped[str] = mapped_column(String(12), index=True)
    question_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    option: Mapped[str] = mapped_column(String(20))
    label: Mapped[str] = mapped_column(Text)  # the option in words
    reason: Mapped[str] = mapped_column(Text)
    followed: Mapped[bool | None] = mapped_column(Boolean)  # None until decided, or when the AI wasn't sure


class Audit(Base):
    """Append-only. Who changed what, from what, to what, and why."""
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    actor: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(20))
    house: Mapped[str | None] = mapped_column(String(10), index=True)
    import_id: Mapped[str | None] = mapped_column(String(12), index=True)
    row_number: Mapped[int | None] = mapped_column(Integer)
    field: Mapped[str | None] = mapped_column(String(40))
    old: Mapped[str | None] = mapped_column(Text)
    new: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)


Index("ix_records_house_status", Record.house, Record.status)


class NoDatabase(RuntimeError):
    pass


def make_sessions(url: str | None = None):
    url = url or os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
    if not url:
        if os.environ.get("VERCEL"):
            # A serverless disk is wiped between requests. Failing loudly beats losing data quietly.
            raise NoDatabase("DATABASE_URL is not set")
        url = "sqlite:///clean-deed.db"
    if url.startswith("sqlite"):
        engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})
        event.listen(engine, "connect", lambda c, _: c.execute("PRAGMA foreign_keys=ON"))
    else:
        url = url.replace("postgres://", "postgresql://", 1).replace("postgresql://", "postgresql+psycopg://", 1)
        # No local pool and no prepared statements: the hosted pooler (Neon) handles both.
        engine = create_engine(url, poolclass=NullPool, connect_args={"prepare_threshold": None})
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)
