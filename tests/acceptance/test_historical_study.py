"""Synthetic execution evidence exercises the historical adapter, independently of native data."""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from packages.strategy_core.costs import ObservedQuote
from packages.strategy_core.research_rules import ResearchRules, RuleCheck, evaluate_group
from packages.strategy_core.signals import Signal
from services.api.historical_study import (
    ChunkedExecutionWitness,
    ExecutionMinute,
    ExecutionWitness,
    HistoricalStudy,
    HistoricalWarmupWitness,
    ReviewedCommission,
    TickRow,
    _portfolios,
    _shorts,
    _validated_quotes,
    historical_coverage,
    historical_study,
)
from services.api.history_replay import HistoricalStep, trace
from services.api.owner_chart import Candle
from services.api.studio import preview_structure
from services.api.workspace import _owner_download
from tools.pack_quote_chunks import pack

START = datetime(2026, 3, 5, tzinfo=UTC)
AT = START + timedelta(hours=60)
PARAMS = HistoricalStudy(
    start=date(2026, 3, 5),
    end=date(2026, 3, 7),
    capital=Decimal(1000),
    lots=Decimal("0.01"),
    spread_ticks=0,
    spread_basis="OBSERVED",
    slippage_ticks=1,
    commission_per_lot_side=Decimal(2),
    smoothing="sma_tr",
    run_count=5,
    entry_window_seconds=60,
    max_entry_ticks=20,
)
RULES = ResearchRules.model_validate(
    {
        "schema_version": 1,
        "entry": {
            "combine": "all",
            "conditions": [
                {"kind": "numeric", "metric": "close_ticks", "op": "lt", "ticks": 340000}
            ],
        },
        "exit": {
            "combine": "any",
            "conditions": [{"kind": "structure", "flag": "choch", "expected": True}],
        },
    }
)


def test_html_report_preserves_structural_provenance_and_escapes_cells(tmp_path: Path):
    day = tmp_path / "xchief-h4-native/XAUUSD.p/H4/2026-03-05"
    day.mkdir(parents=True)
    snapshot = json.dumps(
        {
            "provenance": "XCHIEF_NATIVE_H4",
            "symbol": "XAUUSD.p",
            "time_basis": "UNVERIFIED_DST",
            "input_sha256": ["b" * 64],
            "quality": "BROKER_H4_UNVERIFIED_DST",
            "candles": [
                {
                    "time": int(START.timestamp()) + 14400 * index,
                    "open": 3400,
                    "high": 3405,
                    "low": 3395,
                    "close": 3400,
                }
                for index in range(2)
            ],
        }
    ).encode()
    (day / (hashlib.sha256(snapshot).hexdigest() + ".json")).write_bytes(snapshot)
    coverage = historical_coverage(tmp_path, PARAMS.start, PARAMS.end)
    assert (coverage.calendar_days, coverage.h4_days, coverage.h4_candles) == (3, 1, 2)
    assert coverage.m1_chart_days == 0 and coverage.execution_witness == "MISSING"
    strategy = uuid4()
    report = historical_study(tmp_path, strategy, RULES, PARAMS)
    assert not report.portfolios
    unsafe_value = "<script>fixture</script>"
    report.unavailable["test_reason"] = unsafe_value
    response = _owner_download(strategy, "html", report)
    assert response.media_type == "text/html"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"].endswith('.html"')
    body = response.body.decode("utf-8")
    assert 'lang="fa" dir="rtl"' in body
    assert "STRUCTURAL_ONLY" in body and "UNVERIFIED_DST" in body
    assert "NO_REVIEWED_UTC_AND_COMPLETE_M1_BID_ASK" in body
    assert "&lt;script&gt;fixture&lt;/script&gt;" in body and unsafe_value not in body
    assert "ذخیره به PDF" in body

    witness = tmp_path / "xchief-execution-reviewed" / f"{PARAMS.start}_{PARAMS.end}"
    witness.mkdir(parents=True)
    (witness / ("a" * 64 + ".json")).write_text("{}", encoding="utf-8")
    assert historical_coverage(tmp_path, PARAMS.start, PARAMS.end).execution_witness == "REJECTED"


def test_synthetic_historical_adapter_produces_three_distinct_exits_and_charges_once():
    bars = [
        Candle(
            time=int(START.timestamp()) + i * 14400,
            open=3400,
            high=3405,
            low=3395,
            close=3400,
        )
        for i in range(15)
    ]
    witness = ExecutionWitness.model_construct(
        utc_offset_minutes=0,
        covered_through=AT + timedelta(minutes=5),
        tick_value_per_lot=Decimal(1),
        rollovers=[],
    )
    signal = Signal(
        "synthetic", AT, "SHORT", 1, "trend", Decimal(339800), Decimal(340500), Decimal(340000)
    )
    quotes = (
        ObservedQuote(AT, 339801, 339816),
        ObservedQuote(AT + timedelta(seconds=1), 339800, 339815),
        ObservedQuote(AT + timedelta(minutes=1), 339735, 339750),
        ObservedQuote(AT + timedelta(minutes=3), 340785, 340800),
        ObservedQuote(AT + timedelta(minutes=4), 340985, 341000),
    )

    def apply(**changes):
        settings = HistoricalStudy.model_validate(
            {**PARAMS.model_dump(), "fixed_semantics": "ABSOLUTE_PRICE_V1", "controls": changes}
        )
        return [b.trades[0] for b in _portfolios(settings, witness, bars, [], [signal], quotes)]

    base = apply()
    assert [t.stop_ticks for t in apply(stop_atr="1.25")] == [
        base[0].stop_ticks,
        base[1].stop_ticks + 250,
        base[2].stop_ticks + 250,
    ]
    assert [t.target_ticks for t in apply(target_atr="1.5")] == [
        base[0].target_ticks,
        base[1].target_ticks + 500,
        base[2].target_ticks + 500,
    ]
    assert [t.rejection for t in apply(atr_period=15)] == [
        None,
        "ATR_UNAVAILABLE",
        "ATR_UNAVAILABLE",
    ]
    for fields, reason in [
        ({"side": "LONG"}, "SIDE_FILTER"),
        ({"spread_limit": 14}, "SPREAD_LIMIT"),
        ({"start_hour": 13}, "HOUR_FILTER"),
        ({"end_hour": 12}, "HOUR_FILTER"),
        ({"initial_risk_cap": "0.10"}, "RISK_CAP"),
    ]:
        assert [t.rejection for t in apply(**fields)] == [reason] * 3
    assert apply(side="SHORT", spread_limit=15, start_hour=12, end_hour=13) == base
    with pytest.raises(ValueError):
        apply(start_hour=12, end_hour=12)
    with pytest.raises(ValueError):
        apply(ignore_data_quality=True)

    again = Signal(
        "synthetic-second",
        AT + timedelta(minutes=4, seconds=2),
        "SHORT",
        1,
        "trend",
        Decimal(339800),
        Decimal(340500),
        Decimal(340000),
    )
    more = (*quotes, ObservedQuote(AT + timedelta(minutes=4, seconds=3), 339800, 339815))
    for options, reason in [({"daily_count": 1}, "DAY_CAP"), ({"cooldown": 10}, "SL_COOLDOWN")]:
        cfg = HistoricalStudy.model_validate(
            {**PARAMS.model_dump(), "fixed_semantics": "ABSOLUTE_PRICE_V1", "controls": options}
        )
        out = _portfolios(cfg, witness, bars, [], [signal, again], more)
        assert [b.trades[1].rejection for b in out[1:]] == [reason, reason]
        assert out[0].trades[1].reason == "BUSY"

    books = _portfolios(PARAMS, witness, bars, [], [signal], quotes)
    trades = [book.trades[0] for book in books]
    assert [row.reason for row in trades] == ["TARGET", "STOP", "STOP"]
    assert [row.entry_at for row in trades] == [quotes[1].available_at] * 3
    assert [row.exit_at for row in trades] == [q.available_at for q in quotes[2:]]
    for row in trades:
        assert row.gross_cash - row.net_cash == row.total_cost_cash
        assert row.spread_cash == Decimal("0.15")
        assert row.slippage_cash == Decimal("0.02")
        assert row.commission_cash == Decimal("0.04")
    delayed = _portfolios(
        PARAMS.model_copy(update={"confirmation_delay_seconds": 60, "max_entry_ticks": 100}),
        witness,
        bars,
        [],
        [signal],
        quotes,
    )
    assert [book.trades[0].entry_at for book in delayed] == [quotes[2].available_at] * 3

    expired = _portfolios(
        PARAMS.model_copy(update={"confirmation_delay_seconds": 121, "entry_window_seconds": 120}),
        witness,
        bars,
        [],
        [signal],
        quotes,
    )
    assert [book.trades[0].rejection for book in expired] == ["ENTRY_EXPIRED"] * 3
    assert all(not book.settled for book in expired)

    fees = ReviewedCommission(
        source="XCHIEF_ACCOUNT_TERMS_REVIEWED",
        effective_from=START,
        effective_through=AT + timedelta(hours=4),
        document_sha256="b" * 64,
        entry_usd_per_lot=Decimal(2),
        exit_usd_per_lot=Decimal(3),
    )
    reviewed = _portfolios(PARAMS, witness, bars, [], [signal], quotes, fees)
    assert [book.trades[0].commission_cash for book in reviewed] == [Decimal("0.05")] * 3


def test_synthetic_historical_minutes_reject_changed_close_and_tick_multiplicity():
    minutes = [
        ExecutionMinute(
            opened_at=START + timedelta(minutes=i),
            open_ticks=340000,
            high_ticks=340000,
            low_ticks=340000,
            close_ticks=340000,
            tick_volume=2,
        )
        for i in range(240)
    ]
    ticks = [
        TickRow(at=minute.opened_at, bid=340000, ask=340015) for minute in minutes for _ in range(2)
    ]
    witness = ExecutionWitness(
        schema_version=1,
        source="XCHIEF_XAUUSD_P_REVIEWED",
        covered_from=START,
        covered_through=START + timedelta(hours=4),
        utc_offset_minutes=0,
        evidence_sha256="b" * 64,
        native_h4_sha256=["a" * 64],
        tick_value_per_lot=Decimal(1),
        minutes=minutes,
        ticks=ticks,
        rollovers=[],
    )
    h4 = [Candle(time=int(START.timestamp()), open=3400, high=3400, low=3400, close=3400)]
    assert len(_validated_quotes(witness, h4, ["a" * 64])) == 480
    with pytest.raises(ValueError, match="M1 and tick coverage differ"):
        _validated_quotes(witness.model_copy(update={"ticks": ticks[1:]}), h4, ["a" * 64])
    index = 220
    changed = [
        *minutes[:index],
        minutes[index].model_copy(update={"close_ticks": 340001}),
        *minutes[index + 1 :],
    ]
    with pytest.raises(ValueError, match="M1 and tick coverage differ"):
        _validated_quotes(witness.model_copy(update={"minutes": changed}), h4, ["a" * 64])


def test_selected_entry_rule_filters_the_same_historical_opportunity():
    from packages.strategy_core.research_rules import ClosedObservation

    obs = ClosedObservation(
        provenance="UNVERIFIED_DST",
        metrics={"close_ticks": 339800},
        structure={"bos": True},
    )
    barrier = RULES.model_copy(deep=True)
    barrier.entry.conditions[0] = barrier.entry.conditions[0].model_copy(update={"ticks": 339700})
    row = HistoricalStep(
        close_label_s=int(AT.timestamp()),
        next_observed_label_s=int(AT.timestamp()),
        open_ticks=340100,
        high_ticks=340200,
        low_ticks=339700,
        close_ticks=339800,
        lower_ticks=340000,
        upper_ticks=341000,
        events=["BOS"],
        action="ENTER",
        missing=[],
        short_bos_ticks=340000,
        short_box=None,
        active_box=None,
        entry_check=evaluate_group(RULES.entry, obs),
        exit_check=RuleCheck(outcome="NO_MATCH", missing=[]),
    )
    assert _shorts([row], True)[0].status == "ELIGIBLE"
    assert _shorts([row], False)[0].status == "NO_EXECUTION_EVIDENCE"
    rejected = row.model_copy(update={"entry_check": evaluate_group(barrier.entry, obs)})
    assert _shorts([rejected], True)[0].status == "RULE_REJECTED"
    candles = [
        Candle(time=int(START.timestamp()) + i * 14400, open=3400, high=3401, low=3396, close=3398)
        for i in range(3)
    ]
    assert trace(candles, "H4", RULES, 5)[0][0].entry_check.outcome == "MATCH"
    assert trace(candles, "H4", barrier, 5)[0][0].entry_check.outcome == "NO_MATCH"


def test_native_m1_volume_preserves_ask_only_and_equal_timestamp_rows():
    minutes = [
        ExecutionMinute(
            opened_at=START + timedelta(minutes=i),
            open_ticks=340000,
            high_ticks=340000,
            low_ticks=340000,
            close_ticks=340000,
            tick_volume=1,
            quote_rows=2,
        )
        for i in range(240)
    ]
    ticks = [
        TickRow(at=minute.opened_at, bid=340000, ask=ask, flags=flag)
        for minute in minutes
        for flag, ask in [(2, 340015), (4, 340025)]
    ]
    witness = ExecutionWitness(
        schema_version=2,
        source="XCHIEF_XAUUSD_P_REVIEWED",
        covered_from=START,
        covered_through=START + timedelta(hours=4),
        utc_offset_minutes=0,
        evidence_sha256="b" * 64,
        native_h4_sha256=["a" * 64],
        tick_value_per_lot=Decimal(1),
        minutes=minutes,
        ticks=ticks,
        rollovers=[],
    )
    h4 = [Candle(time=int(START.timestamp()), open=3400, high=3400, low=3400, close=3400)]
    quotes = _validated_quotes(witness, h4, ["a" * 64])
    assert len(quotes) == 480
    assert quotes[0].available_at == quotes[1].available_at
    assert [row.ask_ticks for row in quotes[:2]] == [340015, 340025]
    with pytest.raises(ValueError, match="independent quote counts differ"):
        _validated_quotes(
            witness.model_copy(update={"ticks": ticks[:1] + ticks[2:]}), h4, ["a" * 64]
        )
    bad_flag = ticks[0].model_copy(update={"flags": 4})
    with pytest.raises(ValueError, match="M1 and tick coverage differ"):
        _validated_quotes(
            witness.model_copy(update={"ticks": [bad_flag, *ticks[1:]]}),
            h4,
            ["a" * 64],
        )
    with pytest.raises(ValueError, match="Native volume requires tick flags"):
        ExecutionWitness.model_validate(
            {
                **witness.model_dump(),
                "ticks": [ticks[0].model_copy(update={"flags": None}), *ticks[1:]],
            }
        )


def test_explicit_chunked_subwindow_keeps_results_inside_reviewed_quotes(tmp_path: Path) -> None:
    day = tmp_path / "xchief-h4-native/XAUUSD.p/H4/2026-03-05"
    day.mkdir(parents=True)
    label = int(START.timestamp())
    snapshot = json.dumps(
        {
            "provenance": "XCHIEF_NATIVE_H4",
            "symbol": "XAUUSD.p",
            "time_basis": "UNVERIFIED_DST",
            "input_sha256": ["b" * 64],
            "quality": "BROKER_H4_UNVERIFIED_DST",
            "candles": [
                {"time": label + 14400 * i, "open": 3400, "high": 3400, "low": 3400, "close": 3400}
                for i in range(4)
            ],
        }
    ).encode()
    snapshot_hash = hashlib.sha256(snapshot).hexdigest()
    (day / (snapshot_hash + ".json")).write_bytes(snapshot)
    folder = tmp_path / "xchief-execution-reviewed" / f"{PARAMS.start}_{PARAMS.end}"
    folder.mkdir(parents=True)
    quote_file = tmp_path / "fixture.ndjson"
    start = START + timedelta(hours=4)
    start_micros = int(start.timestamp()) * 1_000_000
    with quote_file.open("w", encoding="ascii") as stream:
        for i in range(480):
            stream.write(json.dumps([start_micros + i * 60_000_000, 340000, 340016, 2]) + "\n")
    quote_hash = hashlib.sha256(quote_file.read_bytes()).hexdigest()
    chunks = pack(quote_file, folder, quote_hash)
    original = ChunkedExecutionWitness(
        schema_version=3,
        source="XCHIEF_XAUUSD_P_REVIEWED",
        covered_from=start,
        covered_through=start + timedelta(hours=8),
        utc_offset_minutes=0,
        evidence_sha256=quote_hash,
        native_h4_sha256=[snapshot_hash],
        tick_value_per_lot=Decimal(1),
        minutes=[
            ExecutionMinute(
                opened_at=start + timedelta(minutes=i),
                open_ticks=340000,
                high_ticks=340000,
                low_ticks=340000,
                close_ticks=340000,
                tick_volume=1,
                quote_rows=1,
            )
            for i in range(480)
        ],
        chunks=chunks.chunks,
        rollovers=[],
    )

    def save(witness):
        for path in folder.glob("*.json"):
            path.unlink()
        data = witness.model_dump_json().encode()
        (folder / (hashlib.sha256(data).hexdigest() + ".json")).write_bytes(data)

    save(original)
    with pytest.raises(ValueError, match="native H4 window"):
        historical_study(tmp_path, uuid4(), RULES, PARAMS)
    save(original.model_copy(update={"selection": "REVIEWED_SUBWINDOW"}))
    report = historical_study(tmp_path, uuid4(), RULES, PARAMS)
    assert report.provenance == "RESEARCH_UNVERIFIED"
    assert report.diagnostics is not None
    assert report.diagnostics.result == "INSUFFICIENT_WARMUP"
    assert report.unavailable["warmup"] == "INSUFFICIENT_REVIEWED_PRE_WINDOW_H4"
    assert report.execution_window is not None
    assert report.execution_window.selection == "REVIEWED_SUBWINDOW"
    assert report.execution_window.covered_from == start
    assert report.execution_window.h4_bars == 2
    assert report.execution_window.excluded_h4_bars == 2
    assert report.h4_steps == 1 and report.tick_count == 480
    assert [bar.time for bar in report.chart_bars] == [
        int(start.timestamp()),
        int(start.timestamp()) + 14400,
    ]
    assert report.chart_bars[-1].events == []
    assert all(not portfolio.trades for portfolio in report.portfolios)
    dated = PARAMS.model_copy(
        update={"commission_basis": "DATED_XCHIEF", "commission_per_lot_side": Decimal(0)}
    )
    assert not historical_coverage(tmp_path, dated.start, dated.end).dated_commission_available
    with pytest.raises(ValueError, match="commission evidence"):
        historical_study(tmp_path, uuid4(), RULES, dated)
    fees = ReviewedCommission(
        source="XCHIEF_ACCOUNT_TERMS_REVIEWED",
        effective_from=original.covered_from,
        effective_through=original.covered_through,
        document_sha256="a" * 64,
        entry_usd_per_lot=Decimal(3),
        exit_usd_per_lot=Decimal(3),
    )
    scoped = original.model_copy(update={"selection": "REVIEWED_SUBWINDOW"})
    save(
        scoped.model_copy(
            update={
                "commission_terms": fees.model_copy(
                    update={"effective_through": original.covered_through - timedelta(seconds=1)}
                )
            }
        )
    )
    assert not historical_coverage(tmp_path, dated.start, dated.end).dated_commission_available
    with pytest.raises(ValueError, match="commission evidence"):
        historical_study(tmp_path, uuid4(), RULES, dated)
    save(scoped.model_copy(update={"commission_terms": fees}))
    assert historical_coverage(tmp_path, dated.start, dated.end).dated_commission_available
    report = historical_study(tmp_path, uuid4(), RULES, dated)
    assert report.costs == "DATED_XCHIEF_COMMISSION" and report.commission_terms == fees
    assert report.provenance == "RESEARCH_UNVERIFIED"

    # This fixture supplies the preceding three closed days and one H4 bar on the entry day.
    hashes = []
    warmup_rows = []
    for day_offset in range(3, -1, -1):
        day_start = START - timedelta(days=day_offset)
        if day_offset:
            target = day.with_name(day_start.date().isoformat())
            target.mkdir()
            envelope = json.loads(snapshot)
            envelope["candles"] = [
                dict(envelope["candles"][0], time=int(day_start.timestamp()) + hour * 3600)
                for hour in range(0, 24, 4)
            ]
            encoded = json.dumps(envelope).encode()
            digest = hashlib.sha256(encoded).hexdigest()
            (target / f"{digest}.json").write_bytes(encoded)
            hours = range(0, 24, 4)
        else:
            digest = snapshot_hash
            hours = range(1)
        hashes.append(digest)
        warmup_rows.extend(
            {
                "opened_at": day_start + timedelta(hours=hour),
                "open_ticks": 340000,
                "high_ticks": 340000,
                "low_ticks": 340000,
                "close_ticks": 340000,
            }
            for hour in hours
        )
    warmup = HistoricalWarmupWitness.model_validate(
        {
            "source": "XCHIEF_NATIVE_H4_POINT_IN_TIME_REVIEWED",
            "snapshot_sha256": hashes,
            "bars": warmup_rows,
        }
    )
    save(scoped.model_copy(update={"warmup": warmup}))
    report = historical_study(tmp_path, uuid4(), RULES, PARAMS)
    assert report.diagnostics is not None and report.diagnostics.warmup_h4 == 19
    assert report.diagnostics.result == "NO_SETUP"
    assert report.h4_steps == 1 and report.tick_count == 480
    assert all(not portfolio.trades for portfolio in report.portfolios)
    wrong = warmup.bars[0].model_copy(update={"high_ticks": 340001})
    save(
        scoped.model_copy(
            update={"warmup": warmup.model_copy(update={"bars": [wrong, *warmup.bars[1:]]})}
        )
    )
    with pytest.raises(ValueError, match="reviewed native H4 archive"):
        historical_study(tmp_path, uuid4(), RULES, PARAMS)


def archive(root: Path, count: int) -> None:
    path = root / "xchief-h4-native/XAUUSD.p/H4/2026-03-05"
    path.mkdir(parents=True)
    data = json.dumps(
        dict(
            provenance="XCHIEF_NATIVE_H4",
            symbol="XAUUSD.p",
            time_basis="UNVERIFIED_DST",
            input_sha256=["a" * 64],
            quality="BROKER_H4_UNVERIFIED_DST",
            candles=[
                dict(
                    time=int(START.timestamp()) + 14400 * i,
                    open=3400 + i,
                    high=3402 + i,
                    low=3399 + i,
                    close=3401 + i,
                )
                for i in range(count)
            ],
        )
    ).encode()
    (path / (hashlib.sha256(data).hexdigest() + ".json")).write_bytes(data)


def test_preview_causal_and_consistent(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        preview_structure(tmp_path, RULES, PARAMS)
    archive(tmp_path / "short", 4)
    archive(tmp_path / "extended", 6)
    p = PARAMS.model_copy(update={"run_count": 3})
    prefix = preview_structure(tmp_path / "short", RULES, p)
    full = preview_structure(tmp_path / "extended", RULES, p)
    assert len(full.frames) == 5
    assert prefix.frames == full.frames[:3]
    assert full.clock == "UNVERIFIED_DST" and full.scope == "STRUCTURE_ONLY"
    report = historical_study(tmp_path / "extended", uuid4(), RULES, p)
    assert not report.portfolios
    for frame, bar in zip(full.frames, report.chart_bars[:-1], strict=True):
        assert frame.confirmed_label == bar.time + 14400
        assert frame.events == bar.events
        assert frame.candle == (bar.open_ticks, bar.high_ticks, bar.low_ticks, bar.close_ticks)
        assert (frame.box[:2] if frame.box else (None, None)) == (
            bar.box_lower_ticks,
            bar.box_upper_ticks,
        )
    other = preview_structure(tmp_path / "extended", RULES, PARAMS)
    assert [f.events for f in full.frames] != [f.events for f in other.frames]


def test_synthetic_studio_box_rules_have_causal_effect():
    from services.api.historical_study import structure_trace

    bars = [
        Candle(
            time=1800000000 + 14400 * i, open=3400 + i, high=3402 + i, low=3399 + i, close=3401 + i
        )
        for i in range(10)
    ]
    bars[5] = Candle(time=bars[5].time, open=3405, high=3406, low=3399, close=3404)

    def simulate(**settings):
        p = HistoricalStudy.model_validate(
            {
                **PARAMS.model_dump(),
                "run_count": 3,
                "fixed_semantics": "ABSOLUTE_PRICE_V1",
                "controls": {"atr_period": 2, **settings},
            }
        )
        return [s.events for s in structure_trace(bars, RULES, p, None, {})[0]]

    reference = simulate()
    assert "BOX_CREATED" in reference[4] and "MITIGATION" in reference[5]
    assert "MITIGATION" not in simulate(mitigation="close")[5]
    assert "BOX_EXPIRED" in simulate(box_age=1)[6] and "BOX_EXPIRED" not in reference[6]
    for filtered in [simulate(min_height="50"), simulate(max_height="0.1")]:
        assert "BOX_CREATED" not in filtered[4]
    with pytest.raises(ValueError):
        simulate(min_height="2", max_height="1")
