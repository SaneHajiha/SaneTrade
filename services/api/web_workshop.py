"""Use the existing private CX-055 cohort without executing the exported HTML."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from services.api.blind_review import ReviewCut
from services.api.blind_review_notes import ReviewNotes, validate_notes

FILES = Path(__file__).resolve().parents[2] / "tools"
DATA_MARKER = '<script type="application/json" id="data">'
MAX_ARTIFACT_BYTES = 1_000_000
MAX_LEDGER_BYTES = 250_000
CUTS = TypeAdapter(tuple[ReviewCut, ...])


class DraftConflict(ValueError):
    """A second writer advanced the ledger revision."""


class WorkshopDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0, strict=True)
    batch: ReviewNotes


def managed_cuts(path: Path) -> tuple[ReviewCut, ...]:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Invalid owner workshop document")
    with path.open("rb") as stream:
        contents = stream.read(MAX_ARTIFACT_BYTES + 1)
    if len(contents) > MAX_ARTIFACT_BYTES:
        raise ValueError("Owner workshop document too large")
    _, marker, tail = contents.decode().partition(DATA_MARKER)
    data, end, _ = tail.partition("</script>")
    if not marker or not end:
        raise ValueError("Missing versioned workshop data")
    model = json.loads(data)
    if not isinstance(model, dict) or model.get("data_class") != "OWNER_REVIEW":
        raise ValueError("Invalid workshop provenance")
    cuts = CUTS.validate_python(model.get("cuts"))
    if (
        len(cuts) != 10
        or len({cut.cut_sha256 for cut in cuts}) != len(cuts)
        or any(not cut.candles for cut in cuts)
    ):
        raise ValueError("Incomplete owner workshop cohort")
    return cuts


def _session_key(cuts: tuple[ReviewCut, ...]) -> str:
    return hashlib.sha256(":".join(cut.cut_sha256 for cut in cuts).encode()).hexdigest()


def _initialize(db: sqlite3.Connection) -> None:
    db.execute("""
        CREATE TABLE IF NOT EXISTS cx055_workshop (
          cohort TEXT PRIMARY KEY, version INTEGER NOT NULL, payload TEXT NOT NULL
        )
    """)


def _connect(path: Path) -> sqlite3.Connection:
    if path.is_symlink():
        raise ValueError("Invalid owner ledger path")
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        if not path.is_file() or path.is_symlink():
            raise ValueError("Invalid owner ledger path") from None
    else:
        os.close(fd)
    return sqlite3.connect(path, timeout=3)


def _read(db: sqlite3.Connection, cohort: str) -> WorkshopDraft:
    row = db.execute(
        "SELECT version,payload FROM cx055_workshop WHERE cohort=?", (cohort,)
    ).fetchone()
    if row:
        return WorkshopDraft(revision=row[0], batch=ReviewNotes.model_validate_json(row[1]))
    return WorkshopDraft(
        revision=0,
        batch=ReviewNotes(schema_version=3, data_class="OWNER_REVIEW", seen_until={}, notes=[]),
    )


def read_draft(path: Path, cuts: tuple[ReviewCut, ...]) -> WorkshopDraft:
    with closing(_connect(path)) as db, db:
        _initialize(db)
        return _read(db, _session_key(cuts))


def save_draft(path: Path, cuts: tuple[ReviewCut, ...], draft: WorkshopDraft) -> int:
    raw = draft.batch.model_dump_json()
    if len(raw.encode()) > MAX_LEDGER_BYTES:
        raise ValueError("Owner workshop draft too large")
    validate_notes(draft.batch, cuts)
    cohort = _session_key(cuts)
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _initialize(db)
        old = _read(db, cohort)
        if old.revision != draft.revision:
            raise DraftConflict("Workshop record has been updated")
        if draft.batch.notes[: len(old.batch.notes)] != old.batch.notes or any(
            draft.batch.seen_until.get(key, 0) < at for key, at in old.batch.seen_until.items()
        ):
            raise ValueError("Saved versions cannot be removed or edited")
        version = old.revision + 1
        db.execute(
            """
            INSERT INTO cx055_workshop(cohort,version,payload) VALUES(?,?,?)
            ON CONFLICT(cohort) DO UPDATE SET version=excluded.version,payload=excluded.payload
        """,
            (cohort, version, raw),
        )
        return version


def web_workshop(cuts: tuple[ReviewCut, ...], existing: WorkshopDraft) -> str:
    model = {
        "data_class": "OWNER_REVIEW",
        "cuts": [cut.model_dump(mode="json") for cut in cuts],
        "server_draft": existing.model_dump(mode="json"),
    }
    data = json.dumps(model, ensure_ascii=False).replace("<", "\\u003c")
    html = (FILES / "blind_review_page.html").read_text(encoding="utf-8")
    return (
        html.replace("__DATA__", data)
        .replace(
            "<script>__SCRIPT__</script>",
            '<script src="/v1/workspace/owner-workshop/review.js" defer></script>',
        )
        .replace(
            '<section class="actions" aria-label="دفتر نمونه‌ها">',
            '<section class="actions" aria-label="دفتر نمونه‌ها">'
            '<button id="save-server" type="button">ذخیرهٔ دفتر خصوصی روی Core</button>',
        )
    )
