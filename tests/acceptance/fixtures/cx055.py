"""Synthetic browser workshop with two tapes whose fourth H1 candles diverge."""

import argparse
from pathlib import Path

from services.api.blind_review import HOUR, PERIOD, ReviewCut
from services.api.blind_review_notes import ReviewNotes, validate_notes
from services.api.owner_chart import Candle
from services.api.workshop_comparison import compare_initial_reviews
from tools.export_blind_owner_review import render

START = 1773619200


def cuts() -> tuple[ReviewCut, ...]:
    context = tuple(
        Candle(time=START - index * PERIOD, open=3400, high=3408, low=3398, close=3402)
        for index in range(5, 0, -1)
    )
    early_hours = tuple(
        Candle(time=START + index * HOUR, open=3401, high=3408, low=3398, close=3402)
        for index in range(3)
    )
    return tuple(
        ReviewCut(
            cut_sha256=digit * 64,
            decision_label=START + PERIOD,
            candles=(Candle(time=START, open=3401, high=high, low=3398, close=close),),
            h4_context=context,
            snapshot_sha256=(digit * 64,),
            input_sha256=(digit * 64,),
            h1_candles=(
                *early_hours,
                Candle(time=START + 3 * HOUR, open=3402, high=high, low=3398, close=close),
            ),
            h1_input_sha256=(digit * 64,),
            h1_status="COMPLETE",
            h1_method="NATIVE_H1",
        )
        for digit, high, close in (("a", 3408, 3406), ("b", 3438, 3436))
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("html", type=Path)
    parser.add_argument("--validate", type=Path)
    args = parser.parse_args()
    if args.validate:
        notes = ReviewNotes.model_validate_json(args.validate.read_bytes())
        validate_notes(notes, cuts(), synthetic=True)
        results = compare_initial_reviews(notes, cuts(), synthetic=True)
        assert [row.status for row in results] == ["MATCH", "OWNER_NOT_REVIEWED"]
        assert results[0].first_engine_cross_label == START + 4 * HOUR
        print(len(notes.notes))
    else:
        args.html.write_text(render(cuts(), synthetic=True), encoding="utf-8")
