"""Poll only the open xChief investor terminal from its own Windows session."""

import argparse
import ctypes
import importlib
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mt5_bridge_ro.raw_capture import Spool, Status, Window, next_window

SYMBOL = "XAUUSD.p"


class CaptureDenied(RuntimeError):
    """The current session is outside the authorized capture scope."""


def require_session(expected: int) -> None:
    if sys.platform != "win32":
        raise RuntimeError("Capture requires a Windows terminal session")
    session = ctypes.c_ulong()
    kernel = ctypes.windll.kernel32
    if not kernel.ProcessIdToSessionId(kernel.GetCurrentProcessId(), ctypes.byref(session)):
        raise RuntimeError("Cannot verify terminal session")
    if not expected or session.value != expected:
        raise RuntimeError("Collector must share the interactive terminal session")


def authorize(mt5: Any, terminal_path: Path) -> int:
    terminal, account = mt5.terminal_info(), mt5.account_info()
    if terminal is None or account is None or not terminal.connected:
        raise ConnectionError("Terminal session unavailable")
    origin = (account.company + " " + account.server).lower()
    if (
        account.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO
        or account.trade_allowed
        or terminal.trade_allowed
        or not any(name in origin for name in ("xchief", "forexchief", "forex chief"))
        or Path(terminal.path).resolve() != terminal_path.parent.resolve()
    ):
        raise CaptureDenied("Capture requires xChief demo investor and Algo Trading disabled")
    return int(terminal.build)


def read_window(
    mt5: Any,
    spool: Spool,
    source: dict[str, object],
    window: Window,
    cursor: int | None,
    terminal_path: Path,
) -> bool:
    source = {**source, "capture_started_utc": datetime.now(UTC).isoformat()}
    ticks = mt5.copy_ticks_range(
        SYMBOL,
        datetime.fromtimestamp(window.start, UTC),
        datetime.fromtimestamp(window.stop + 1, UTC),
        mt5.COPY_TICKS_ALL,
    )
    received_at = datetime.now(UTC).isoformat()
    api_status = mt5.last_error()[0]
    authorize(mt5, terminal_path)
    if ticks is None:
        raise ConnectionError("Tick range failed")
    flags = {
        "crossed_or_nonpositive": int(
            ((ticks["ask"] < ticks["bid"]) | (ticks["bid"] <= 0) | (ticks["ask"] <= 0)).sum()
        ),
        "outside_requested_seconds": int(
            ((ticks["time"] < window.start) | (ticks["time"] > window.stop)).sum()
        ),
        "timestamp_regressions": int((ticks["time_msc"][1:] < ticks["time_msc"][:-1]).sum()),
        "api_status": int(api_status),
    }
    status: Status = "CAPTURED" if len(ticks) else "EMPTY_UNVERIFIED"
    if api_status != 1:
        status = "SOURCE_ERROR"
    elif cursor is not None and window.stop < cursor:
        status = "CLOCK_REGRESSION"
    spool.append(
        source=source,
        received_utc=received_at,
        status=status,
        window=window,
        payload=ticks.tobytes(order="C"),
        row_count=len(ticks),
        dtype=repr(ticks.dtype.descr),
        flags=flags,
        cursor=window.stop
        if api_status == 1 and source.get("lane") != "recent" and status != "CLOCK_REGRESSION"
        else None,
    )
    return bool(api_status == 1)


@contextmanager
def writer_lease(path: Path) -> Iterator[None]:
    # A Windows file lock prevents a leftover worker from writing beside its replacement.
    locking = importlib.import_module("msvcrt")
    with path.with_suffix(".lease").open("a+b") as lease:
        lease.seek(0)
        locking.locking(lease.fileno(), locking.LK_NBLCK, 1)
        try:
            yield
        finally:
            lease.seek(0)
            locking.locking(lease.fileno(), locking.LK_UNLCK, 1)


def capture(mt5: Any, args: argparse.Namespace, spool: Spool) -> None:
    attached = False
    terminal_build: int | None = None
    source: dict[str, object] = {"broker": "xChief", "mode": "demo", "symbol": SYMBOL}
    recent: int | None = None
    while True:
        window = None
        try:
            if not attached:
                attached = bool(mt5.initialize(str(args.terminal), timeout=6000))
                if not attached:
                    raise ConnectionError("Cannot attach to the open terminal")
            terminal_build = authorize(mt5, args.terminal)
            source["terminal_build"] = terminal_build
            quote = mt5.symbol_info_tick(SYMBOL)
            if quote is None:
                raise ConnectionError("No current quote in terminal")
            cursor = spool.cursor()
            latest = int(quote.time)
            source["quote_label_ms"] = getattr(quote, "time_msc", None)
            window = next_window(cursor, latest, overlap=10, limit=120)
            behind = window.stop < latest - 1
            if behind and recent != latest - 1:
                # A bounded second observation preserves fresh ticks without ever
                # moving the contiguous recovery cursor. Overlap remains raw.
                fresh = Window(latest - 60, latest - 1)
                try:
                    if read_window(
                        mt5, spool, {**source, "lane": "recent"}, fresh, None, args.terminal
                    ):
                        recent = fresh.stop
                except ConnectionError:
                    # An unavailable recent window must not starve the recovery lane.
                    # Permission errors are not caught here. Recheck before any next read.
                    authorize(mt5, args.terminal)
                    spool.append(
                        source={**source, "lane": "recent"},
                        received_utc=datetime.now(UTC).isoformat(),
                        status="SOURCE_ERROR",
                        window=fresh,
                    )
            if not behind:
                recent = None
            if window.stop != cursor:
                lane = "backfill" if behind else "contiguous"
                read_window(mt5, spool, {**source, "lane": lane}, window, cursor, args.terminal)
            spool.heartbeat("CONNECTED", datetime.now(UTC).isoformat(), terminal_build)
        except ConnectionError:
            spool.append(
                source=source,
                received_utc=datetime.now(UTC).isoformat(),
                status="SOURCE_ERROR",
                window=window,
            )
            spool.heartbeat("DISCONNECTED", datetime.now(UTC).isoformat(), terminal_build)
            mt5.shutdown()
            attached = False
        except CaptureDenied:
            spool.heartbeat("PERMISSION_BLOCKED", datetime.now(UTC).isoformat(), terminal_build)
            raise
        time.sleep(15)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--terminal", required=True, type=Path)
    parser.add_argument("--session", required=True, type=int)
    parser.add_argument("--spool", required=True, type=Path)
    parser.add_argument("--vendor", required=True, type=Path)
    parser.add_argument("--reserve-bytes", type=int, default=2 * 1024**3)
    args = parser.parse_args()
    require_session(args.session)
    sys.path.insert(0, str(args.vendor))
    mt5 = importlib.import_module("MetaTrader5")
    with writer_lease(args.spool):
        spool = Spool(args.spool, args.reserve_bytes)
        try:
            capture(mt5, args, spool)
        finally:
            mt5.shutdown()
            spool.close()


if __name__ == "__main__":
    main()
