"""Content-addressed, bounded xChief quote access in native sequence order."""

import hashlib
from bisect import bisect_right
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime, timedelta
from itertools import accumulate
from pathlib import Path
from struct import Struct
from typing import NamedTuple, overload

from pydantic import Field

from packages.strategy_core.costs import ObservedQuote
from packages.strategy_core.research_rules import StrictModel

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
RECORD = Struct("<qQQI")
CHUNK_ROWS = 32_768


class Chunk(StrictModel):
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    rows: int = Field(strict=True, gt=0, le=CHUNK_ROWS)


class NativeRow(NamedTuple):
    micros: int
    bid: int
    ask: int
    flags: int

    @property
    def at(self) -> datetime:
        return EPOCH + timedelta(microseconds=self.micros)


class QuoteChunks(Sequence[ObservedQuote]):
    def __init__(
        self,
        root: Path,
        chunks: list[Chunk],
        *,
        heartbeat: Callable[[], None] | None = None,
    ) -> None:
        if root.is_symlink() or not root.is_dir():
            raise ValueError("Invalid quote chunk directory")
        self.root = root
        self.chunks = tuple(chunks)
        self.ends = tuple(accumulate(chunk.rows for chunk in chunks))
        self.heartbeat = heartbeat
        self._cached_index = -1
        self._cached = b""

    def __len__(self) -> int:
        return self.ends[-1] if self.ends else 0

    def _read(self, index: int) -> bytes:
        if index != self._cached_index:
            chunk = self.chunks[index]
            location = self.root / (chunk.sha256 + ".bin")
            if location.is_symlink() or not location.is_file():
                raise ValueError("Missing or invalid witness chunk")
            length = chunk.rows * RECORD.size
            with location.open("rb") as stream:
                body = stream.read(length + 1)
            if len(body) != length or hashlib.sha256(body).hexdigest() != chunk.sha256:
                raise ValueError("Witness chunk length or checksum mismatch")
            self._cached = body
            self._cached_index = index
            if self.heartbeat:
                self.heartbeat()
        return self._cached

    def records(self) -> Iterator[NativeRow]:
        for index in range(len(self.chunks)):
            for record in RECORD.iter_unpack(self._read(index)):
                yield NativeRow(*record)

    def __iter__(self) -> Iterator[ObservedQuote]:
        for row in self.records():
            yield ObservedQuote(row.at, row.bid, row.ask)

    @overload
    def __getitem__(self, index: int) -> ObservedQuote: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[ObservedQuote]: ...

    def __getitem__(self, index: int | slice) -> ObservedQuote | Sequence[ObservedQuote]:
        if isinstance(index, slice):
            return _QuoteView(self, range(*index.indices(len(self))))
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        which = bisect_right(self.ends, index)
        start = self.ends[which - 1] if which else 0
        row = NativeRow(*RECORD.unpack_from(self._read(which), (index - start) * RECORD.size))
        return ObservedQuote(row.at, row.bid, row.ask)


class _QuoteView(Sequence[ObservedQuote]):
    def __init__(self, tape: QuoteChunks, indices: range) -> None:
        self.tape = tape
        self.indices = indices

    def __len__(self) -> int:
        return len(self.indices)

    @overload
    def __getitem__(self, index: int) -> ObservedQuote: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[ObservedQuote]: ...

    def __getitem__(self, index: int | slice) -> ObservedQuote | Sequence[ObservedQuote]:
        if isinstance(index, slice):
            return _QuoteView(self.tape, self.indices[index])
        return self.tape[self.indices[index]]
