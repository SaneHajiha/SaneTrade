"""Append one synthetic observation, with no broker transport or clock supplied by clients."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator
from sqlalchemy import Connection, text

from packages.strategy_core.backtest import ReplayTrade, ResearchAccount, tick_backtest
from packages.strategy_core.costs import ObservedQuote, Scenario
from packages.strategy_core.research_rules import StrictModel
from packages.strategy_core.signals import Signal
from services.api.audit import append_event
from services.api.workspace_signals import SignalDocument


class Terms(StrictModel):
    decision: Literal["TRACK", "REJECT", "IGNORE"]
    atr_ticks: int = Field(strict=True, ge=1, le=10**6)
    max_deviation: int = Field(strict=True, ge=0, le=10**6)
    slip_ticks: int = Field(strict=True, ge=0, le=10000)
    fee_hundredths: int = Field(strict=True, ge=0, le=100000)


class PaperInput(StrictModel):
    provenance: Literal["SYNTHETIC"]
    request_id: UUID
    prior_position: int = Field(strict=True, ge=0, le=511)
    bid: int = Field(strict=True, ge=1, le=10**9)
    ask: int = Field(strict=True, ge=1, le=10**9)
    terms: Terms | None = None

    @model_validator(mode="after")
    def check(self) -> "PaperInput":
        if self.bid > self.ask or (self.terms is not None) != (self.prior_position == 0):
            raise ValueError("Provide terms once and an uncrossed observation")
        return self


class PaperRecord(StrictModel):
    provenance: Literal["SYNTHETIC"] = "SYNTHETIC"
    model: Literal["fill-relative-v1"] = "fill-relative-v1"
    signal_id: UUID
    position: int
    observed_at: AwareDatetime
    terms: Terms
    bid: int
    ask: int
    trades: list[ReplayTrade]
    closed: bool
    fingerprint: str


class PaperConflict(ValueError):
    """The client must reload before advancing the paper stream."""


def recent(conn: Connection, key: UUID) -> list[PaperRecord]:
    rows = conn.scalars(
        text(
            "SELECT document FROM workspace_paper "
            "WHERE signal_id=:id ORDER BY position DESC LIMIT 50"
        ),
        {"id": key},
    )
    return [PaperRecord.model_validate(r) for r in rows]


def advance(conn: Connection, key: UUID, body: PaperInput) -> PaperRecord:
    doc = conn.scalar(
        text("SELECT document FROM workspace_signals WHERE id=:id FOR UPDATE"), {"id": key}
    )
    if not doc:
        raise PaperConflict
    source = SignalDocument.model_validate(doc)
    duplicate = conn.execute(
        text(
            "SELECT observation,document FROM workspace_paper "
            "WHERE signal_id=:id AND request_id=:req"
        ),
        {"id": key, "req": body.request_id},
    ).one_or_none()
    if duplicate:
        if duplicate.observation != body.model_dump(mode="json"):
            raise PaperConflict
        return PaperRecord.model_validate(duplicate.document)
    prior = conn.execute(
        text(
            "SELECT observed_at,observation,document FROM workspace_paper "
            "WHERE signal_id=:id ORDER BY position"
        ),
        {"id": key},
    ).all()
    if body.prior_position != len(prior):
        raise PaperConflict
    now: datetime = conn.execute(text("SELECT clock_timestamp()")).scalar_one().astimezone(UTC)
    terms = body.terms
    previous = ""
    if prior:
        last = PaperRecord.model_validate(prior[-1].document)
        if (
            last.closed
            or now <= last.observed_at
            or now.date() != prior[0].observed_at.astimezone(UTC).date()
        ):
            raise PaperConflict
        previous = last.fingerprint
        terms = last.terms
    elif not source.available_at < now < source.expires_at or conn.scalar(
        text("SELECT 1 FROM workspace_signals WHERE supersedes=:id"), {"id": key}
    ):
        raise PaperConflict
    if terms is None:
        raise PaperConflict
    quotes = [
        ObservedQuote(r.observed_at, r.observation["bid"], r.observation["ask"]) for r in prior
    ]
    quotes.append(ObservedQuote(now, body.bid, body.ask))
    fee = Decimal(terms.fee_hundredths) / 100
    signal = Signal(
        str(key),
        source.available_at,
        source.side,
        1,
        "trend",
        Decimal(source.entry_ticks),
        Decimal(source.entry_ticks),
    )
    trades = tick_backtest(
        (signal,),
        tuple(quotes),
        scenario=Scenario(
            "base",
            Decimal(1),
            terms.slip_ticks,
            terms.slip_ticks,
            fee,
            fee,
            timedelta(microseconds=1),
            source.expires_at - source.available_at,
        ),
        account=ResearchAccount(
            Decimal("0.01"), Decimal(1), Decimal(1), Decimal(20), Decimal(terms.max_deviation)
        ),
        pip_size=Decimal("0.01"),
        entry_atr_ticks={str(key): Decimal(terms.atr_ticks)},
        atr_reward_multiple=Decimal(2),
        rollovers=(),
        observed_through=now,
    )
    if len(trades) != 2:
        raise PaperConflict
    record = PaperRecord(
        signal_id=key,
        position=len(prior) + 1,
        terms=terms,
        observed_at=now,
        bid=body.bid,
        ask=body.ask,
        trades=list(trades),
        closed=all(t.reason != "OPEN" for t in trades),
        fingerprint="",
    )
    record.fingerprint = hashlib.sha256(
        json.dumps(
            [
                previous,
                source.model_dump(mode="json"),
                body.model_dump(mode="json"),
                record.model_dump(mode="json", exclude={"fingerprint"}),
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()
    conn.execute(
        text("""
        INSERT INTO workspace_paper(signal_id,position,request_id,observed_at,observation,document)
        VALUES (:id,:pos,:req,:at,CAST(:obs AS jsonb),CAST(:doc AS jsonb))
    """),
        dict(
            id=key,
            pos=record.position,
            req=body.request_id,
            at=now,
            obs=body.model_dump_json(),
            doc=record.model_dump_json(),
        ),
    )
    append_event(
        conn,
        "workspace.paper.observed",
        {"signal": str(key), "position": record.position, "sha256": record.fingerprint},
    )
    return record
