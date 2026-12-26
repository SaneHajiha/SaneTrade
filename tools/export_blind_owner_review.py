"""Generate private offline review or check unsigned notes against the same source."""

import argparse
import json
import os
from pathlib import Path

from services.api.blind_review import ReviewCut, build_review_cuts
from services.api.review_notes import validate_batch

TEMPLATE = Path(__file__).with_name("owner_review.html")


def render_review(cuts: tuple[ReviewCut, ...], *, synthetic: bool = False) -> str:
    payload = json.dumps([cut.model_dump(mode="json") for cut in cuts]).replace("<", "\\u003c")
    html = TEMPLATE.read_text(encoding="utf-8")
    return html.replace("__SOURCE__", "SYNTHETIC" if synthetic else "xChief").replace(
        "__DATA__", payload
    )


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("output", type=Path, nargs="?")
    cli.add_argument("--h1-source", action="append", type=Path, default=[])
    cli.add_argument("--validate-notes", type=Path)
    args = cli.parse_args()
    if bool(args.output) == bool(args.validate_notes):
        cli.error("Supply either an output HTML file or --validate-notes")
    cuts = build_review_cuts(args.root, history_sources=args.h1_source)
    if len(cuts) != 10:
        raise ValueError("Ten review windows are required")
    if args.validate_notes:
        try:
            with args.validate_notes.open("rb") as stream:
                notes = validate_batch(stream.read(2_000_001), cuts)
        except ValueError:
            cli.error("Review validation failed. Check source, schema, price and event order.")
        print(
            json.dumps(
                {
                    "valid_notes": len(notes),
                    "cuts": len({n.cut_sha256 for n in notes}),
                    "owner_approval": False,
                }
            )
        )
        return
    html = render_review(cuts)
    fd = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write(html)
    print(
        json.dumps(
            {
                "cuts": len(cuts),
                "h1_complete": sum(c.h1_status == "COMPLETE" for c in cuts),
                "version": 3,
                "time_basis": "UNVERIFIED_DST",
                "reviewed": 0,
            }
        )
    )


if __name__ == "__main__":
    main()
