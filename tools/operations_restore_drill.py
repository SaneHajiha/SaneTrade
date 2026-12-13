"""Verify an isolated restore of synthetic Parquet and a credential-free terminal profile."""

import argparse
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import pyarrow as pa

from packages.data.lake import SCHEMA, Provenance, digest, read_range, verified_chunk, write_chunk


def drill() -> dict[str, object]:
    with TemporaryDirectory(prefix="sanetrade-isolated-restore-") as directory:
        root = Path(directory)
        source, backup, restored = (root / name for name in ("source", "backup", "restored"))
        for folder in (source, backup, restored):
            folder.mkdir(mode=0o700)
        start = datetime(2026, 3, 16, tzinfo=UTC)
        data = pa.Table.from_pydict(
            {
                "event_time": [start, start, start + timedelta(seconds=1)],
                "bid_ticks": [120, 120, 121],
                "ask_ticks": [121, 121, 122],
            },
            schema=SCHEMA,
        )
        manifest = write_chunk(source, data, Provenance("SYNTHETIC", None, "restore-drill"))
        parquet, record = verified_chunk(source, manifest)
        profile = source / "terminal-profile.json"
        profile.write_text(
            json.dumps(
                {
                    "provenance": "SYNTHETIC",
                    "terminal_mode": "investor",
                    "symbol": "XAUUSD.p",
                    "algo_trading": False,
                    "terminal_version": "fixture",
                }
            ),
            encoding="utf-8",
        )
        input_files = (manifest, parquet, profile)
        for item in input_files:
            relative = item.relative_to(source)
            saved, copy = backup / relative, restored / relative
            saved.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            copy.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            copyfile(item, saved)
            copyfile(saved, copy)
            if os.name == "posix":
                saved.chmod(0o600)
                copy.chmod(0o600)
                if (saved.stat().st_mode | copy.stat().st_mode) & 0o077:
                    raise ValueError("Restore fixture is accessible outside its owner")
            if digest(item) != digest(saved) or digest(saved) != digest(copy):
                raise ValueError("Restore checksum mismatch")
        readback = read_range(
            restored, restored / manifest.relative_to(source), start, start + timedelta(seconds=2)
        )
        if readback.height != data.num_rows or readback.get_column("bid_ticks").to_list() != [
            120,
            120,
            121,
        ]:
            raise ValueError("Restored Parquet lost observations or multiplicity")
        return {
            "provenance": "SYNTHETIC",
            "restore": "PASS",
            "files": len(input_files),
            "parquet_rows": int(str(record["rows"])),
            "profile_sha256": digest(restored / profile.name),
            "filesystem_modes": "0700/0600 checked"
            if os.name == "posix"
            else "NTFS ACL not assessed",
            "source": "isolated temporary fixture",
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(drill(), indent=2) + "\n", encoding="utf-8")
