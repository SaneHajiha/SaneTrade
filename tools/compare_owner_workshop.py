"""Compare an owner-exported annotation batch with the causal H1 check."""

import argparse
import json
from pathlib import Path

from services.api.blind_review_notes import ReviewNotes
from services.api.web_workshop import MAX_LEDGER_BYTES, managed_cuts
from services.api.workshop_comparison import compare_initial_reviews


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cohort", type=Path)
    parser.add_argument("notes", type=Path)
    args = parser.parse_args()
    with args.notes.open("rb") as stream:
        raw = stream.read(MAX_LEDGER_BYTES + 1)
    if len(raw) > MAX_LEDGER_BYTES:
        raise ValueError("Annotation batch is too large")
    results = compare_initial_reviews(
        ReviewNotes.model_validate_json(raw), managed_cuts(args.cohort)
    )
    print(
        json.dumps(
            {
                "scope": "H1_BOS_ON_OWNER_LOCKED_B_ONLY",
                "time_basis": "SERVER_LABEL_ONLY",
                "qualifies_strategy_baseline": False,
                "samples": [row.model_dump() for row in results],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
