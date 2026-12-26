from tools.compare_tester_oracle import compare


def test_offline_tester_comparator_counts_missing_and_differing_synthetic_events(tmp_path):
    reference = tmp_path / "synthetic-core.csv"
    oracle = tmp_path / "synthetic-oracle.csv"
    header = "candidate,sequence,available_at,kind,price_ticks,net_minor\n"
    fixture = [f"{i:064x},1,2026-03-16T12:00:00Z,ENTRY,247,\n" for i in range(1, 5)]
    reference.write_text(header + "".join(fixture), encoding="utf-8")
    oracle.write_text(header + "".join(fixture), encoding="utf-8")
    assert compare(reference, oracle) == {
        "common": 4,
        "missing_from_oracle": 0,
        "extra_in_oracle": 0,
        "different": 0,
    }
    oracle.write_text(
        header + fixture[0].replace(",247,", ",248,") + "".join(fixture[1:3]),
        encoding="utf-8",
    )
    assert compare(reference, oracle) == {
        "common": 3,
        "missing_from_oracle": 1,
        "extra_in_oracle": 0,
        "different": 1,
    }
