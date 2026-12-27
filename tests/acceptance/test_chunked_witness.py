"""Large synthetic witness parity, restart and integrity checks."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from services.api.historical_study import (
    ChunkedExecutionWitness,
    ExecutionMinute,
    _validated_quotes,
)
from services.api.owner_chart import Candle
from services.api.quote_chunks import CHUNK_ROWS
from tools.pack_quote_chunks import pack


def test_large_witness_resumes_without_losing_native_order_or_ask_only_rows(tmp_path: Path):
    start = datetime(2026, 3, 5, tzinfo=UTC)
    start_micros = int(start.timestamp()) * 1_000_000
    rows_per_minute = 510
    source = tmp_path / "synthetic.ndjson"
    with source.open("w", encoding="ascii", newline="\n") as stream:
        for minute in range(240):
            stamp = start_micros + minute * 60_000_000
            for index in range(rows_per_minute):
                flags = 2 if not index else 4
                ask = 340015 + index % 20
                stream.write(json.dumps([stamp, 340000, ask, flags]) + "\n")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    destination = tmp_path / "witness"
    interrupted = pack(source, destination, digest, max_new_chunks=1)
    assert not interrupted.complete and interrupted.chunks[0].rows == CHUNK_ROWS
    assert interrupted.next_byte < source.stat().st_size
    finalized = pack(source, destination, digest)
    assert finalized.complete and finalized.chunks[0] == interrupted.chunks[0]
    assert pack(source, destination, digest) == finalized
    witness = ChunkedExecutionWitness(
        schema_version=3,
        source="XCHIEF_XAUUSD_P_REVIEWED",
        covered_from=start,
        covered_through=start + timedelta(hours=4),
        utc_offset_minutes=0,
        evidence_sha256=digest,
        native_h4_sha256=["a" * 64],
        tick_value_per_lot=Decimal(1),
        minutes=[
            ExecutionMinute(
                opened_at=start + timedelta(minutes=i),
                open_ticks=340000,
                high_ticks=340000,
                low_ticks=340000,
                close_ticks=340000,
                tick_volume=1,
                quote_rows=rows_per_minute,
            )
            for i in range(240)
        ],
        chunks=finalized.chunks,
        rollovers=[],
    )
    h4 = [Candle(time=int(start.timestamp()), open=3400, high=3400, low=3400, close=3400)]
    quotes = _validated_quotes(witness, h4, ["a" * 64], destination)
    assert len(quotes) == 122_400
    assert quotes[CHUNK_ROWS - 1].available_at == quotes[CHUNK_ROWS].available_at
    nearby = quotes[CHUNK_ROWS - 2 : CHUNK_ROWS + 2]
    assert [row.ask_ticks for row in nearby] == [
        340015 + index % rows_per_minute % 20 for index in range(CHUNK_ROWS - 2, CHUNK_ROWS + 2)
    ]
    corrupt = destination / "chunks" / (finalized.chunks[1].sha256 + ".bin")
    corrupt.write_bytes(corrupt.read_bytes() + b"\x00")
    with pytest.raises(ValueError, match="checksum mismatch"):
        pack(source, destination, digest)
    with pytest.raises(ValueError, match="checksum mismatch"):
        _validated_quotes(witness, h4, ["a" * 64], destination)
