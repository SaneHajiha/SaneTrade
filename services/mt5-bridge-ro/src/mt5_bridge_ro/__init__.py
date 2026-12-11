"""Contract and seeded terminal for the read-only bridge."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from random import Random
from threading import RLock
from typing import Protocol


@dataclass(frozen=True)
class Tick:
    time_label: datetime
    bid_ticks: int
    ask_ticks: int
    flags: int = 0


@dataclass(frozen=True)
class Bar:
    opened_at: datetime
    open_ticks: int
    high_ticks: int
    low_ticks: int
    close_ticks: int
    spread_ticks: int


@dataclass(frozen=True)
class Deal:
    external_ref: str
    time_label: datetime


@dataclass(frozen=True)
class Heartbeat:
    connected: bool
    source: str
    time_label: datetime


class Terminal(Protocol):
    def heartbeat(self) -> Heartbeat: ...
    def account_info(self) -> dict[str, str | int]: ...
    def symbol_info(self, symbol: str) -> dict[str, str | int]: ...
    def ticks(self, symbol: str, start: datetime, stop: datetime) -> tuple[Tick, ...]: ...
    def rates(self, symbol: str, start: datetime, stop: datetime) -> tuple[Bar, ...]: ...
    def deals(self, start: datetime, stop: datetime) -> tuple[Deal, ...]: ...


class ReadOnlyBridge:
    def __init__(self, terminal: Terminal):
        self._terminal = terminal
        self._lock = RLock()

    def heartbeat(self) -> Heartbeat:
        with self._lock:
            return self._terminal.heartbeat()

    def account_info(self) -> dict[str, str | int]:
        with self._lock:
            return self._terminal.account_info()

    def symbol_info(self, symbol: str) -> dict[str, str | int]:
        with self._lock:
            return self._terminal.symbol_info(symbol)

    def ticks(self, symbol: str, start: datetime, stop: datetime) -> tuple[Tick, ...]:
        with self._lock:
            return self._terminal.ticks(symbol, start, stop)

    def rates(self, symbol: str, start: datetime, stop: datetime) -> tuple[Bar, ...]:
        with self._lock:
            return self._terminal.rates(symbol, start, stop)

    def deals(self, start: datetime, stop: datetime) -> tuple[Deal, ...]:
        with self._lock:
            return self._terminal.deals(start, stop)


@dataclass(frozen=True)
class Fault:
    disconnected: bool = False
    duplicate: bool = False
    shift: timedelta = timedelta()
    delay: timedelta = timedelta()


class MockTerminal:
    def __init__(self, start: datetime, seed: int, minutes: int, fault: Fault = Fault()):
        if start.tzinfo is None or minutes < 1:
            raise ValueError("Expected a timezone-aware start and a positive duration")
        if fault.delay < timedelta():
            raise ValueError("Delay must be nonnegative")
        self.now = start
        self.fault = fault
        random = Random(seed)  # noqa: S311 — reproducible synthetic ticks
        self._ticks = tuple(
            Tick(start + timedelta(minutes=i), bid, bid + 20)
            for i in range(minutes)
            for bid in (200_000 + random.randint(-100, 100),)
        )

    def heartbeat(self) -> Heartbeat:
        return Heartbeat(not self.fault.disconnected, "SYNTHETIC", self.now + self.fault.shift)

    def _require(self, symbol: str = "XAUUSD") -> None:
        if self.fault.disconnected:
            raise ConnectionError("Synthetic terminal disconnected")
        if symbol != "XAUUSD":
            raise ValueError("Unknown synthetic symbol")

    def account_info(self) -> dict[str, str | int]:
        self._require()
        return {"source": "SYNTHETIC", "broker": "xChief", "mode": "demo", "currency": "USD"}

    def symbol_info(self, symbol: str) -> dict[str, str | int]:
        self._require(symbol)
        return {"source": "SYNTHETIC", "symbol": symbol, "tick_size": "0.01", "digits": 2}

    def ticks(self, symbol: str, start: datetime, stop: datetime) -> tuple[Tick, ...]:
        self._require(symbol)
        if start >= stop:
            raise ValueError("Invalid range")
        fault = self.fault
        return tuple(
            Tick(tick.time_label + fault.shift, tick.bid_ticks, tick.ask_ticks, tick.flags)
            for tick in self._ticks
            if start <= tick.time_label + fault.shift < stop
            and tick.time_label + fault.delay <= self.now
            for _ in range(2 if fault.duplicate else 1)
        )

    def rates(self, symbol: str, start: datetime, stop: datetime) -> tuple[Bar, ...]:
        return tuple(
            Bar(
                tick.time_label,
                tick.bid_ticks,
                tick.bid_ticks,
                tick.bid_ticks,
                tick.bid_ticks,
                tick.ask_ticks - tick.bid_ticks,
            )
            for tick in dict.fromkeys(self.ticks(symbol, start, stop))
        )

    def deals(self, start: datetime, stop: datetime) -> tuple[Deal, ...]:
        self._require()
        if start >= stop:
            raise ValueError("Invalid range")
        return ()
