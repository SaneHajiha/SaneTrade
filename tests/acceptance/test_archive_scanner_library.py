from services.api.archive_scanner import scanner
from services.api.baseline_library import library_result
from services.api.owner_chart import Candle


def test_research_scanner_is_causal_at_the_newest_closed_bar_and_stops_across_gap():
    day = 1773619200
    values = [(110 - i, 112 - i, 105 - i, 107 - i) for i in range(5)]
    values += [(103, 105, 97, 98), (98, 102, 95, 97)]
    tape = [
        Candle(time=day + i * 14400, open=o, high=h, low=low, close=c)
        for i, (o, h, low, c) in enumerate(values)
    ]
    assert scanner(tape).last_closed_label == tape[-1].time
    result = scanner(tape)
    assert result.status == "RESEARCH_CANDIDATE"
    assert result.bos_ticks == 10100 and result.stop_ticks == 12100
    assert result.target_ticks == 5800 and result.expiry_label is None
    assert scanner(tape[:-1]).status != "RESEARCH_CANDIDATE"
    assert (
        scanner(
            [*tape[:-1], tape[-1].model_copy(update={"time": tape[-1].time + 14400})]
        ).last_closed_label
        is None
    )


def test_baseline_library_has_seven_shared_replays_and_cannot_promote():
    result = library_result()
    assert result.provenance == "SYNTHETIC" and result.decision == "NO_CANDIDATE"
    baseline = {"momentum", "range_break", "mean_reversion"}
    assert (
        result.summaries.keys()
        == result.adjusted_tails.keys()
        == baseline
        | {
            "trend",
            "volatility_break",
            "mtf_structure",
            "ensemble",
        }
    )
    assert all(result.summaries[name].settled > 0 for name in baseline)
