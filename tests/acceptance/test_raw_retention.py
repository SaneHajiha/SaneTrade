from datetime import UTC, datetime

from infra.backup_raw_replica import plan_retention


def test_retention_plans_only_expired_valid_names_and_preserves_latest_minimum(tmp_path):
    for day in (1, 2, 3):
        (tmp_path / f"replica-2026010{day}T012345Z.sqlite3").write_bytes(b"synthetic")
    (tmp_path / "replica-not-a-date.sqlite3").write_bytes(b"ignored")
    base = datetime(2026, 3, 16, tzinfo=UTC)
    report = plan_retention(tmp_path, days=30, minimum=2, now=base)
    assert report["backups"] == 3 and report["eligible_count"] == 1
    assert report["eligible_bytes"] == len(b"synthetic")
    assert len(list(tmp_path.iterdir())) == 4
