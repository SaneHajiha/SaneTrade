"""Export an offline owner workshop or validate a private notes batch."""

import argparse
import json
import os
from pathlib import Path

from services.api.blind_review import ReviewCut, build_review_cuts
from services.api.blind_review_notes import ReviewNotes, validate_notes
from services.api.review_notes import validate_batch as validate_archived_batch

ASSETS = Path(__file__).resolve().parent


def render(cuts: tuple[ReviewCut, ...], *, synthetic: bool = False) -> str:
    data = json.dumps(
        {
            "data_class": "SYNTHETIC" if synthetic else "OWNER_REVIEW",
            "cuts": [cut.model_dump(mode="json") for cut in cuts],
        }
    ).replace("<", "\\u003c")
    template = (ASSETS / "blind_review_page.html").read_text(encoding="utf-8")
    javascript = (ASSETS / "blind_review_page.js").read_text(encoding="utf-8")
    return template.replace("__SCRIPT__", javascript).replace("__DATA__", data)


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("output", type=Path, nargs="?")
    cli.add_argument("--h1-source", action="append", type=Path, default=[])
    cli.add_argument("--validate-notes", type=Path)
    cli.add_argument(
        "--archive-pr12", action="store_true", help="Validate the archived array format"
    )
    args = cli.parse_args()
    if (args.validate_notes is None) == (args.output is None):
        cli.error("Choose either an HTML output or --validate-notes")
    if args.archive_pr12 and not args.validate_notes:
        cli.error("--archive-pr12 is only for validating preserved records")
    cuts = build_review_cuts(
        args.root, history_sources=args.h1_source, archive_pr12=args.archive_pr12
    )
    if len(cuts) != 10:
        raise ValueError("Ten review cuts are not available")
    if args.validate_notes:
        if args.validate_notes.stat().st_size > 250_000:
            raise ValueError("Review notes file exceeds the workshop limit")
        try:
            if args.archive_pr12:
                archived = validate_archived_batch(args.validate_notes.read_bytes(), cuts)
                print(json.dumps({"valid_notes": len(archived), "format": "ARCHIVE_PR12"}))
                return
            payload = ReviewNotes.model_validate_json(args.validate_notes.read_bytes())
            validate_notes(payload, cuts)
        except ValueError as exc:
            raise SystemExit(
                "Invalid review notes. Check the version, sample, and replay evidence."
            ) from exc
        print(json.dumps({"valid_notes": len(payload.notes), "version": payload.schema_version}))
        return
    with os.fdopen(
        os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8"
    ) as file:
        file.write(render(cuts))
    print(
        json.dumps(
            {
                "cuts": len(cuts),
                "h1_complete": sum(cut.h1_status == "COMPLETE" for cut in cuts),
                "h4_context_before_first_step": [len(cut.h4_context) for cut in cuts],
                "version": 3,
                "time_basis": "UNVERIFIED_DST",
                "reviewed": 0,
            }
        )
    )


if __name__ == "__main__":
    main()
