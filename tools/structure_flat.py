"""CX-053. One integer transition loop, independent of the broker and optional JIT.

Rows use one-based bar references, zero meaning absent. Bounds and timestamps
are checked before packing. Mirror the event ledger, including immutable snapshots.
"""

KINDS = (
    "",
    "BOS",
    "BOS_OPPOSITE",
    "CHOCH_WARN",
    "RUN_CONFIRMED",
    "BOX_SUPERSEDED",
    "LIFT",
    "BOX_CREATED",
    "MITIGATION",
    "MITIGATION_AMBIGUOUS",
    "BOX_CONFIRMED",
    "BOX_INVALIDATED",
    "BOX_EXPIRED",
    "RESEARCH_SIGNAL_CANDIDATE",
)
STATUS = ("TEMP", "CONFIRMED", "SUPERSEDED", "INVALIDATED", "EXPIRED")
# header | up/down legs | last up/down confirmation | pending | active
WIDTH = 5 + 4 * 9 + 4 + 9


def reduce_tape(rows, p, states, events, emit_trace):
    """Advance scratch state 0, optionally record all closed-bar checkpoints.

    Both replay modes use this exact function. State is supplied by the caller
    and never aliases the inputs or other trials. Doubled midpoints avoid floats.
    """
    s = states[0]
    active = s[45:54]
    pending = s[41:45]
    total = 0
    for i in range(1, len(rows)):
        o, h, low, c, stamp, range_at, range_lo, range_hi, min_h, max_h = rows[i]
        start_seq = total
        old = active.copy()
        q = pending.copy()
        direction = old[0] or q[0]
        continuing = reversal = lift = False
        # Reserve at most 12 event rows per input. In throughput mode reuse them.
        base = total if emit_trace else 0
        e = events[base : base + 12]
        n = 0
        if direction:
            down = direction == -1
            near = (old[1] if down else old[2]) if old[0] else (q[1] if down else q[2])
            far = (old[2] if down else old[1]) if old[0] else (q[2] if down else q[1])
            beyond = direction * (c - near) > 0
            reversal = bool(old[0]) and direction * (c - far) < 0
            continuing = beyond and (not old[0] or s[3] != old[3])
            lift = (
                bool(old[0]) and not beyond and not reversal and (low < near if down else h > near)
            )
            if lift and direction * (o - near) > 0:
                lift = p[9] == 1 or (p[9] == 2 and direction * (c - near) < 0)
            if reversal or continuing:
                if reversal:
                    s[5:23] = 0
                s[0] = -direction if reversal else direction
                e[n, 0] = 2 if reversal else 1
                e[n, 1] = 1
                e[n, 2] = s[0]
                e[n, 3:] = old
                n += 1
            elif not beyond:
                s[3] = 0
            if old[0] and not reversal and (h > far if down else low < far):
                e[n, 0] = 3
                e[n, 1] = 1
                e[n, 2] = -direction
                e[n, 3:] = old
                n += 1
        for side in range(2):
            sign = 1 - 2 * side
            leg = s[5 + 9 * side : 14 + 9 * side]
            if leg[0] and p[6] and i - leg[1] >= p[6]:
                leg[:] = 0
            last = leg[0]
            prev = i - 1 if p[4] else last
            inside = False
            if prev:
                inside = (
                    (rows[prev, 2] < low and h < rows[prev, 1])
                    if p[5]
                    else (rows[prev, 2] <= low and h <= rows[prev, 1])
                )
            body = abs(c - o)
            color = 0 if inside or body * p[3] <= (h - low) * p[2] else (1 if c > o else -1)
            extreme = h if not side else low
            if color == sign and (
                not last or (h > rows[last, 1] if not side else low < rows[last, 2])
            ):
                if not last:
                    leg[1] = i
                    leg[5] = h
                    leg[6] = low
                    leg[7] = max(o, c)
                    leg[8] = min(o, c)
                else:
                    leg[5] = max(leg[5], h)
                    leg[6] = min(leg[6], low)
                    leg[7] = max(leg[7], o, c)
                    leg[8] = min(leg[8], o, c)
                leg[0] = i
                leg[2] += 1
                if leg[2] == p[1]:
                    e[n, 0] = 4
                    e[n, 1] = 2
                    e[n, 2] = sign
                    e[n, 3:] = 0
                    n += 1
                    opposite = s[32:41] if not side else s[23:32]
                    valid = True
                    if p[8] == 0:
                        anchor = leg[6] if not side else leg[5]
                    elif p[8] == 1:
                        anchor = opposite[2]
                        valid = bool(opposite[0]) and rows[opposite[0], 4] < rows[leg[1], 4]
                    elif p[8] == 2:
                        anchor = range_lo if not side else range_hi
                        valid = bool(range_at) and range_at < rows[leg[1], 4]
                    else:
                        anchor = leg[8] if not side else leg[7]
                    height = sign * (extreme - anchor)
                    if valid and height > 0 and min_h <= height <= max_h:
                        pending[0] = sign
                        pending[1] = anchor if not side else extreme
                        pending[2] = extreme if not side else anchor
                        pending[3] = i
                    run = s[23 + 9 * side : 32 + 9 * side]
                    run[:] = leg
                    run[2] = extreme
                    leg[:] = 0
            elif (
                not last
                or p[0] == 0
                or (
                    p[0] == 2
                    and (
                        (color == sign and p[7])
                        or (color == -sign and body * p[13] > (h - low) * p[12])
                    )
                )
            ):
                leg[:] = 0
            else:
                leg[3] += 1
                leg[4] = max(leg[4], rows[last, 1] - low if not side else h - rows[last, 2])
        create = continuing and q[0] == direction
        if lift or create:
            if old[0]:
                e[n, 0] = 5
                e[n, 1] = 3
                e[n, 2] = direction
                e[n, 3:] = old
                e[n, 11] = 2
                n += 1
            s[1] += 1
            active[0] = direction
            active[3] = s[1]
            active[4] = i
            active[8] = 0
            if lift:
                if direction == 1:
                    active[2] = h
                else:
                    active[1] = low
                active[6] = old[1] + old[2]
                active[7] = 1
                s[3] = 0
            else:
                active[1] = q[1]
                active[2] = q[2]
                active[5] = q[1] + q[2]
                active[6:8] = 0
                s[3] = s[1]
                if (
                    pending[0] == q[0]
                    and pending[1] == q[1]
                    and pending[2] == q[2]
                    and rows[pending[3], 4] == rows[q[3], 4]
                ):
                    pending[:] = 0
            e[n, 0] = 6 if lift else 7
            e[n, 1] = 3
            e[n, 2] = direction
            e[n, 3:] = active
            n += 1
        elif continuing and old[0]:
            s[3] = old[3]
        if old[0] and not create and not reversal and not old[8] and stamp > rows[old[4], 4]:
            mid = old[1] + old[2]
            approach = direction * (2 * rows[i - 1, 3] - mid) > 0
            sample = c if p[10] == 1 else (low if direction == 1 else h)
            if approach and direction * (2 * sample - mid) <= 0:
                ambiguous = lift or (p[10] == 2 and not 2 * low <= mid <= 2 * h)
                e[n, 0] = 9 if ambiguous else 8
                e[n, 1] = 4
                e[n, 2] = direction
                e[n, 3:] = old
                n += 1
                if not ambiguous:
                    active[8] = 1
                    e[n, 0] = 10
                    e[n, 1] = 5
                    e[n, 2] = direction
                    e[n, 3:] = active
                    n += 1
        if reversal or (active[0] and p[11] and i - active[4] > p[11]):
            e[n, 0] = 11 if reversal else 12
            e[n, 1] = 5
            e[n, 2] = active[0]
            e[n, 3:] = active
            e[n, 11] = 3 if reversal else 4
            n += 1
            active[:] = 0
            s[3] = 0
        if continuing or reversal:
            e[n, 0] = 13
            e[n, 1] = 6
            e[n, 2] = s[0]
            e[n, 3:] = active
            n += 1
        total = start_seq + n
        s[2] = total
        s[4] = i
        if emit_trace:
            states[i, :] = s
    return total
