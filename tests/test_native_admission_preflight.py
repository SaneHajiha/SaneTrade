import csv
import json
from pathlib import Path

from tools.audit_native_execution_input import audit


def test_preflight_splits_missing_minutes_and_rejects_mismatched_h4(tmp_path: Path) -> None:
    rates = tmp_path / "rates.json"
    ticks = tmp_path / "ticks.csv"
    first = 1_798_502_400
    assert first % 14_400 == 0
    missing = first + 14_400 + 60
    minutes = [at for at in range(first, first + 4 * 14_400, 60) if at != missing]
    rates.write_text(
        json.dumps(
            {
                "M1": [[at, 10, 10, 10, 10, 1] for at in minutes],
                "H4": [
                    [first, 10, 10, 10, 10],
                    [first + 14_400, 10, 10, 10, 10],
                    [first + 2 * 14_400, 10, 11, 10, 10],
                    [first + 3 * 14_400, 10, 10, 10, 10],
                ],
            }
        ),
        encoding="utf-8",
    )
    with ticks.open("w", encoding="ascii", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("native_msc", "bid", "ask", "flags"))
        writer.writerows((at * 1000, 10, 11, 2) for at in minutes)
    result = audit(ticks, rates)
    preflight = result["h4_admission_preflight"]
    assert isinstance(preflight, dict)
    assert result["execution_admitted"] is False
    assert preflight["h4_with_missing_or_mismatched_m1"] == 1
    assert preflight["h4_ohlc_mismatch"] == 1
    assert preflight["h4_complete"] == 2
    assert preflight["consecutive_segments_in_broker_labels"] == [
        {"from_label_s": first, "through_label_s": first + 14_400, "h4_count": 1},
        {"from_label_s": first + 3 * 14_400, "through_label_s": first + 4 * 14_400, "h4_count": 1},
    ]
    assert preflight["whole_day_selection_candidates"] == []
