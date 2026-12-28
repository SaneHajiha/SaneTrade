"""Self-contained printable research report with escaped values."""

from collections.abc import Sequence
from datetime import datetime
from html import escape
from io import StringIO

from services.api.report_xlsx import Cell, Sheet

SECTION_NAMES = {
    "Summary": "خلاصهٔ پرتفوی‌ها",
    "Trades": "دفتر معاملات",
    "Provenance": "منشأ و محدودیت داده",
    "Candidates": "فرصت‌های بررسی‌شده",
    "Research metrics": "سنجه‌های پژوهشی",
    "Settled balance": "مسیر موجودی تسویه‌شده",
    "Periods": "عملکرد دوره‌ای",
}

STYLE = """
html{font-family:system-ui,sans-serif;color:#131b24;background:#fff}
body{margin:2rem auto;max-width:90rem;padding:0 1rem}
h1{font-size:1.75rem}h2{font-size:1.25rem}
.banner{border:1px solid #53667c;padding:.6rem 1rem;border-radius:.4rem}
section{margin-block:1.5rem}.table{overflow:auto}
table{width:100%;border-collapse:collapse;font-size:.88rem}
th,td{text-align:start;border:1px solid #bdc5cc;padding:.4rem;overflow-wrap:anywhere}
th{background:#edf1f5}td{vertical-align:top}
@media print{ @page{size:A4 landscape;margin:12mm}body{margin:0;padding:0}
 .table{overflow:visible}table{font-size:.67rem}th,td{padding:.2rem}
 thead{display:table-header-group}tr{break-inside:avoid}h2{break-after:avoid}}
"""


def _value(cell: Cell) -> str:
    if cell is None:
        return "—"
    return escape(cell.isoformat() if isinstance(cell, datetime) else str(cell))


def printable_report(provenance: str, explanation: str, sheets: Sequence[Sheet]) -> str:
    with StringIO() as output:
        output.write(
            '<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" '
            "content=\"default-src 'none'; style-src 'unsafe-inline'; "
            "base-uri 'none'; form-action 'none'\">"
            f"<title>گزارش پژوهش SaneTrade</title><style>{STYLE}</style><main>"
            "<h1>گزارش پژوهش SaneTrade</h1>"
            f'<p class="banner"><bdi>{escape(provenance)}</bdi> · {escape(explanation)}</p>'
            "<p>برای ذخیرهٔ نسخهٔ PDF، از بخش چاپ مرورگر گزینهٔ ذخیره به PDF را انتخاب کنید.</p>"
        )
        for name, rows in sheets:
            output.write(f"<section><h2>{escape(SECTION_NAMES[name])}</h2>")
            if len(rows) < 2:
                output.write("<p>ردیفی برای نمایش وجود ندارد.</p></section>")
                continue
            output.write('<div class="table"><table><thead><tr>')
            columns, *data = rows
            output.write(
                "".join(f'<th scope="col"><bdi>{_value(value)}</bdi></th>' for value in columns)
            )
            output.write("</tr></thead><tbody>")
            for row in data:
                output.write("<tr>")
                output.write("".join(f"<td><bdi>{_value(value)}</bdi></td>" for value in row))
                output.write("</tr>")
            output.write("</tbody></table></div></section>")
        output.write("</main></html>")
        return output.getvalue()
