"""Validate private, owner-reviewed annotations with explicit source and time basis."""

import hmac
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal, Self
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Connection, text

from services.api.audit import append_event

type Marker = Literal[
    "A",
    "B",
    "BOX_HIGH",
    "BOX_LOW",
    "BOS",
    "CHOCH",
    "MITIGATION",
    "DISCOUNT",
    "VALID_CANDLE",
    "INVALID_CANDLE",
    "SWING",
    "REJECT",
    "ENTRY",
    "SL",
    "TP",
]


class ChartMark(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Marker
    display_time: int = Field(ge=946684800, le=4102444800)
    price: Decimal = Field(gt=0, le=10**9, decimal_places=8)


class OwnerFixture(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    source: Literal["OWNER_REFERENCE"]
    time_basis: Literal["UNVERIFIED_DST", "EXPLICIT_UTC"]
    source_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    input_offset_seconds: Literal[0, 7200, 10800]
    timeframe: Literal["M1", "M15", "H1", "H4"]
    direction: Literal["DOWN", "UP"]
    rationale: str = Field(min_length=8, max_length=1000)
    from_time: int = Field(ge=946684800, le=4102444800)
    through_time: int = Field(ge=946684800, le=4102444800)
    marks: tuple[ChartMark, ...] = Field(min_length=4, max_length=80)
    parent_id: UUID | None = None
    dataset: Literal["xchief-h4-native", "xchief-m1-derived"] | None = None

    @model_validator(mode="after")
    def valid_marks(self) -> Self:
        if self.dataset is not None and (
            self.time_basis != "UNVERIFIED_DST"
            or self.input_offset_seconds != 0
            or self.timeframe != ("H4" if self.dataset == "xchief-h4-native" else "M1")
        ):
            raise ValueError("Invalid native chart reference")
        mandatory: set[Marker] = {"A", "B", "BOX_HIGH", "BOX_LOW"}
        labels = [mark.label for mark in self.marks]
        if any(labels.count(label) != 1 for label in mandatory):
            raise ValueError("A, B and one top and bottom are required")
        if not self.from_time <= self.through_time or any(
            not self.from_time <= mark.display_time <= self.through_time for mark in self.marks
        ):
            raise ValueError("Marks must lie in the declared chart interval")
        levels = {mark.label: mark.price for mark in self.marks}
        if levels["BOX_LOW"] >= levels["BOX_HIGH"] or not self.rationale.strip():
            raise ValueError("Invalid box or rationale")
        return self


class ReviewedFixture(OwnerFixture):
    id: UUID
    version: int
    approved_at: datetime
    signature: str = Field(pattern=r"^[a-f0-9]{64}$")
    comparison_status: Literal["BLOCKED_BASELINE_OPEN"] = "BLOCKED_BASELINE_OPEN"


def list_fixtures(conn: Connection) -> list[ReviewedFixture]:
    return [
        ReviewedFixture.model_validate(
            {
                **item.document,
                "id": item.id,
                "version": item.version,
                "approved_at": item.approved_at,
                "signature": item.signature,
            }
        )
        for item in conn.execute(
            text("""
            SELECT id,version,approved_at,document,signature FROM owner_fixtures
            ORDER BY approved_at DESC,id LIMIT 100
        """)
        )
    ]


def fixture_signature(
    key: bytes,
    identity: UUID,
    version: int,
    approved: datetime,
    value: OwnerFixture,
) -> str:
    record = {
        "id": str(identity),
        "version": version,
        "approved_at": approved.astimezone(UTC).isoformat(),
        "document": value.model_dump(
            mode="json", exclude={"dataset"} if value.dataset is None else None
        ),
    }
    return hmac.digest(
        key,
        b"SaneTrade Owner fixture v1\0"
        + json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(),
        "sha256",
    ).hex()


def save_fixture(conn: Connection, value: OwnerFixture, signing_key: bytes) -> ReviewedFixture:
    version = 1
    if value.parent_id:
        parent = conn.execute(
            text("SELECT version, document FROM owner_fixtures WHERE id=:id"),
            {"id": value.parent_id},
        ).one_or_none()
        if not parent or any(
            parent.document.get(field) != getattr(value, field)
            for field in ("source_sha256", "timeframe", "input_offset_seconds", "dataset")
        ):
            raise HTTPException(409, "fixture_parent_mismatch")
        version = parent.version + 1
    key = uuid4()
    approved = datetime.now(UTC)
    signature = fixture_signature(signing_key, key, version, approved, value)
    inserted = conn.execute(
        text("""
            INSERT INTO owner_fixtures(id,parent_id,version,document,approved_at,signature)
            VALUES (:id,:parent,:version,CAST(:document AS jsonb),:approved,:signature)
            ON CONFLICT(parent_id) DO NOTHING RETURNING id
        """),
        {
            "id": key,
            "parent": value.parent_id,
            "version": version,
            "document": value.model_dump_json(),
            "approved": approved,
            "signature": signature,
        },
    ).scalar_one_or_none()
    if inserted is None:
        raise HTTPException(409, "fixture_already_revised")
    append_event(conn, "workspace.fixture.approve", {"id": str(key), "version": version})
    return ReviewedFixture(
        id=key, version=version, approved_at=approved, signature=signature, **value.model_dump()
    )
