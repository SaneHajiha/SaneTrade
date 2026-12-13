"""Portable evidence reports for the bounded synthetic fixture."""

import csv
import html
import io
import json
from typing import Literal

from services.api.research_preview import PREVIEW_COST, PREVIEW_SPREAD_TICKS, build_preview

type Export = Literal["json", "csv", "html", "md"]
EXTENSIONS: dict[Export, str] = {
    "json": "application/json",
    "csv": "text/csv",
    "html": "text/html",
    "md": "text/markdown",
}


def report_payload() -> dict[str, object]:
    preview = build_preview().model_dump(mode="json", exclude={"frames"})
    return {
        **preview,
        "schema_version": 1,
        "fixture": "sanetrade-research-preview-v1",
        "partitions_used": ["SYNTHETIC"],
        "market_tiers": {"T0": 0, "T1": 0, "T2": 0},
        "annualized_return": None,
        "annualized_return_reason": "INSUFFICIENT_HORIZON",
        "real_candidate": "NO_CANDIDATE",
        "cost_model": {
            "spread_ticks": PREVIEW_SPREAD_TICKS,
            "entry_slippage_ticks": PREVIEW_COST.entry_slippage_ticks,
            "exit_slippage_ticks": PREVIEW_COST.exit_slippage_ticks,
            "commission_per_side": str(PREVIEW_COST.entry_commission_per_lot),
            "currency": "SYNTHETIC",
        },
        "negative_control": {
            "kind": "SEEDED_ZERO_MEAN_NORMAL",
            "seed": preview["seed"],
            "observations_per_candidate": preview["observations"],
        },
    }


def export_report(kind: Export) -> str:
    report = report_payload()
    if kind == "json":
        return json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    values = [(key, json.dumps(value, ensure_ascii=False)) for key, value in report.items()]
    if kind == "csv":
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer)
        writer.writerow(("شاخص", "مقدار"))
        writer.writerows(values)
        return buffer.getvalue()
    if kind == "html":
        body = "".join(
            f"<tr><th scope='row'>{html.escape(key)}</th>"
            f"<td><bdi>{html.escape(value)}</bdi></td></tr>"
            for key, value in values
        )
        return (
            "<!doctype html><html lang='fa' dir='rtl'><meta charset='utf-8'>"
            "<title>گزارش پژوهش مصنوعی</title><h1>گزارش پژوهش مصنوعی</h1>"
            "<table><caption>شاخص‌ها</caption><thead><tr>"
            "<th scope='col'>شاخص</th><th scope='col'>مقدار</th></tr></thead>"
            f"<tbody>{body}</tbody></table></html>"
        )
    return "# گزارش پژوهش مصنوعی\n\n" + "\n".join(f"- {key} — `{value}`" for key, value in values)
