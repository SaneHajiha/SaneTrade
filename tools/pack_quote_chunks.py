"""Pack an already reviewed private UTC quote tape without sorting or discarding rows."""

import argparse
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import Field

from packages.strategy_core.research_rules import StrictModel
from services.api.quote_chunks import CHUNK_ROWS, RECORD, Chunk, NativeRow, QuoteChunks


class Checkpoint(StrictModel):
    source_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    next_byte: int = Field(strict=True, ge=0)
    last_micros: int | None = None
    chunks: list[Chunk] = Field(max_length=8192)
    complete: bool


def _replace(path: Path, contents: bytes) -> None:
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _pack_row(raw: bytes, previous: int | None) -> NativeRow:
    value = json.loads(raw)
    if not isinstance(value, list) or len(value) != 4 or any(type(v) is not int for v in value):
        raise ValueError("Expected UTC microseconds, Bid, Ask and flags as integers")
    row = NativeRow(*value)
    if not (
        0 <= row.micros <= 3_900_000_000_000_000
        and 0 < row.bid <= row.ask <= 10**12
        and 0 <= row.flags < 2**32
        and (previous is None or row.micros >= previous)
    ):
        raise ValueError("Invalid or out-of-order quote row")
    return row


def pack(
    source: Path, target: Path, expected_sha256: str, *, max_new_chunks: int | None = None
) -> Checkpoint:
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    if target.is_symlink():
        raise ValueError("Packing directory must be private and directly mounted")
    root = target / "chunks"
    root.mkdir(mode=0o700, exist_ok=True)
    if root.is_symlink():
        raise ValueError("Unexpected chunk directory")
    state_path = target / "packing-checkpoint.json"
    if state_path.is_symlink():
        raise ValueError("Unexpected checkpoint link")
    with source.open("rb") as stream:
        before = os.fstat(stream.fileno())
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected_sha256:
            raise ValueError("Reviewed quote source digest differs")
        if state_path.exists():
            state = Checkpoint.model_validate_json(state_path.read_bytes())
            if state.source_sha256 != expected_sha256 or state.next_byte > before.st_size:
                raise ValueError("Checkpoint does not match the reviewed quote source")
            for _ in QuoteChunks(root, state.chunks).records():
                pass
        else:
            state = Checkpoint(
                source_sha256=expected_sha256,
                next_byte=0,
                chunks=[],
                complete=False,
            )
        if state.complete:
            return state
        stream.seek(state.next_byte)
        appended = 0
        while max_new_chunks is None or appended < max_new_chunks:
            body = bytearray()
            rows = 0
            previous = state.last_micros
            for _ in range(CHUNK_ROWS):
                raw = stream.readline(257)
                if not raw:
                    break
                if len(raw) > 256:
                    raise ValueError("Quote row exceeds the packer input bound")
                row = _pack_row(raw, previous)
                body.extend(RECORD.pack(*row))
                previous = row.micros
                rows += 1
            after = os.fstat(stream.fileno())
            if (after.st_mtime_ns, after.st_size) != (before.st_mtime_ns, before.st_size):
                raise ValueError("Reviewed quote source changed during packing")
            if not rows:
                if not state.chunks:
                    raise ValueError("Cannot pack an empty quote tape")
                state.complete = True
                _replace(state_path, state.model_dump_json().encode())
                break
            if len(state.chunks) == 8192:
                raise ValueError("Quote witness exceeds the approved number of chunks")
            digest = hashlib.sha256(body).hexdigest()
            _replace(root / (digest + ".bin"), bytes(body))
            state.chunks.append(Chunk(sha256=digest, rows=rows))
            state.last_micros = previous
            state.next_byte = stream.tell()
            _replace(state_path, state.model_dump_json().encode())
            appended += 1
    return state


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--source-sha256", required=True)
    args = parser.parse_args()
    result = pack(args.source, args.output, args.source_sha256)
    print(
        json.dumps(
            {
                "complete": result.complete,
                "chunks": len(result.chunks),
                "rows": sum(chunk.rows for chunk in result.chunks),
                "source_sha256": result.source_sha256,
            }
        )
    )


if __name__ == "__main__":
    main()
