"""Slow independent transition oracle. Only data types are shared with the engine."""

import hashlib
import json
from dataclasses import asdict, replace
from datetime import datetime
from decimal import Decimal
from fractions import Fraction

from packages.strategy_core.geometry import Box
from packages.strategy_core.runs import RunConfirmed, RunLeg, RunState
from packages.strategy_core.structure import BoxVersion, Candidate, StructureEvent, StructureState


def encode(obj):
    return json.dumps(
        asdict(obj),
        sort_keys=True,
        separators=(",", ":"),
        default=lambda x: (
            x.isoformat(timespec="microseconds") if isinstance(x, datetime) else str(x)
        ),
    ).encode()


def count(bar, history, side, policy, reset):
    leg = history.up if side == 1 else history.down
    idx = history.index
    if reset or (policy.max_span and idx - leg.from_index >= policy.max_span):
        leg = RunLeg()
    prev = leg.last_counted
    ref = history.prior if policy.inside_ref == "immediate_prev" else prev
    o, h, low, c = bar.open_ticks, bar.high_ticks, bar.low_ticks, bar.close_ticks
    width = h - low
    body = side * (c - o)
    inside = ref and min(low - ref.low_ticks, ref.high_ticks - h) >= int(policy.inside_strict)
    neutral = inside or abs(body) <= Fraction(policy.doji_body_ratio) * width
    past = prev and (prev.high_ticks if side == 1 else -prev.low_ticks)
    edge = h if side == 1 else -low
    if neutral or body < 0 or (past is not None and edge <= past):
        if not prev or policy.variant == "A":
            return RunLeg(), None
        if policy.variant == "C" and not neutral:
            if (body > 0 and policy.reset_on_stall) or -body > Fraction(
                policy.opposite_reset_body_ratio
            ) * width:
                return RunLeg(), None
        stretch = past - (low if side == 1 else -h)
        return replace(
            leg, skipped=leg.skipped + 1, rally_ticks=max(leg.rally_ticks, stretch)
        ), None
    first = leg.from_index if prev else idx
    now = bar.times.available_at
    start = leg.started_at if prev else now
    bounds = (
        max(h, leg.counted_high if prev else h),
        min(low, leg.counted_low if prev else low),
        max(o, c, leg.body_high if prev else o),
        min(o, c, leg.body_low if prev else o),
    )
    if leg.count + 1 < policy.count:
        return RunLeg(bar, first, leg.count + 1, leg.skipped, leg.rally_ticks, start, *bounds), None
    event = RunConfirmed(
        "UP" if side == 1 else "DOWN",
        now,
        edge * side,
        idx - first + 1,
        leg.skipped,
        leg.rally_ticks,
        start,
        *bounds,
    )
    return RunLeg(), event


def geometry(run, other, history, policy, atr):
    up = run.direction == "UP"
    match policy.geometry:
        case "G1":
            base = run.counted_low if up else run.counted_high
        case "G3":
            base = run.body_low if up else run.body_high
        case "G2":
            if not other or other.available_at >= run.started_at:
                return None
            base = other.boundary_ticks
        case "G2b":
            if not history or history.available_at >= run.started_at:
                return None
            base = history.low if up else history.high
        case _:
            raise ValueError("Geometry")
    delta = (run.boundary_ticks - base) * (1 if up else -1)
    if delta <= 0:
        return None
    for limit, sign in ((policy.min_height_atr, 1), (policy.max_height_atr, -1)):
        if limit is not None and (
            not atr or not atr.is_finite() or atr <= 0 or (delta - limit * atr) * sign < 0
        ):
            return None
    x, y = sorted((run.boundary_ticks, base))
    return Candidate(
        run.direction, Box(x, y, Decimal(x + y) / 2, policy.geometry, run.available_at)
    )


def reference(s, b, p, atr_ticks=None, prior_range=None):
    prev = s.runs.prior
    t = b.times.available_at
    if prev and (prev.times.event_time >= b.times.event_time or prev.times.available_at > t):
        raise ValueError("Out of order")
    emitted = []
    digest = hashlib.sha256(encode(s)).hexdigest()

    def log(phase, kind, d, box=None):
        emitted.append(
            StructureEvent(s.sequence + len(emitted) + 1, digest, t, kind, phase, d, box)
        )

    live = s.active
    next_box = live
    candidate = s.pending
    trend = s.trend
    seen = s.last_break_version
    version = s.version
    flip = push = shift = False
    pivot = live or (candidate and candidate.geometry)
    if pivot:
        direction = live.direction if live else candidate.direction
        sign = 1 if direction == "UP" else -1
        inverse = "DOWN" if sign == 1 else "UP"
        lo, hi = sorted([pivot.lower * sign, pivot.upper * sign])
        low, high = sorted([sign * b.high_ticks, sign * b.low_ticks])
        start, finish = b.open_ticks * sign, b.close_ticks * sign
        flip = bool(live and finish < lo)
        push = finish > hi and (not live or live.version != seen)
        if flip:
            trend = inverse
            log(1, "BOS_OPPOSITE", inverse, live)
        elif push:
            trend = direction
            log(1, "BOS", direction, live)
        elif finish <= hi:
            seen = None
        if live and not flip:
            if low < lo:
                log(1, "CHOCH_WARN", inverse, live)
            shift = finish <= hi < high and (
                start <= hi
                or p.gap == "count_as_bos"
                or (p.gap == "require_body_cross" and finish < hi)
            )
    up, recent_up = count(b, s.runs, 1, p.runs, flip)
    down, recent_down = count(b, s.runs, -1, p.runs, flip)
    runs = RunState(s.runs.index + 1, b, up, down)
    for run, other in ((recent_up, s.last_down), (recent_down, s.last_up)):
        if run:
            log(2, "RUN_CONFIRMED", run.direction)
            candidate = geometry(run, other, prior_range, p, atr_ticks) or candidate
    promote = push and s.pending and s.pending.direction == direction
    if shift or promote:
        version += 1
        if live:
            log(3, "BOX_SUPERSEDED", direction, replace(live, status="SUPERSEDED"))
        if shift:
            next_box = BoxVersion(
                version,
                direction,
                min(live.lower, b.low_ticks) if sign < 0 else live.lower,
                max(live.upper, b.high_ticks) if sign > 0 else live.upper,
                live.initial_midpoint,
                Decimal(live.lower + live.upper) / 2,
                t,
                runs.index,
            )
            log(3, "LIFT", direction, next_box)
            seen = None
        else:
            g = s.pending.geometry
            next_box = BoxVersion(
                version, direction, g.lower, g.upper, g.midpoint, None, t, runs.index
            )
            log(3, "BOX_CREATED", direction, next_box)
            seen = version
            if candidate == s.pending:
                candidate = None
    elif push and live:
        seen = live.version
    if live and not flip and not promote and live.status == "TEMP" and prev and t > live.created_at:
        mid = lo + hi
        if (
            prev.close_ticks * sign * 2 > mid
            and 2 * (finish if p.mitigation == "close" else low) <= mid
        ):
            if shift or (p.mitigation == "touch" and high * 2 < mid):
                log(4, "MITIGATION_AMBIGUOUS", direction, live)
            else:
                log(4, "MITIGATION", direction, live)
                next_box = replace(live, status="CONFIRMED")
                log(5, "BOX_CONFIRMED", direction, next_box)
    if flip or (next_box and p.max_box_age and next_box.created_index + p.max_box_age < runs.index):
        label = "INVALIDATED" if flip else "EXPIRED"
        log(5, "BOX_" + label, direction, replace(next_box, status=label))
        next_box = seen = None
    if push or flip:
        log(6, "RESEARCH_SIGNAL_CANDIDATE", trend, next_box)
    return StructureState(
        runs,
        trend,
        next_box,
        candidate,
        recent_up or s.last_up,
        recent_down or s.last_down,
        seen,
        version,
        s.sequence + len(emitted),
    ), tuple(emitted)
