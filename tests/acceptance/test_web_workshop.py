from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from services.api.blind_review import ReviewCut
from services.api.blind_review_notes import ReviewNote, ReviewNotes
from services.api.main import make_app
from services.api.owner_chart import Candle
from services.api.settings import Settings
from services.api.web_workshop import (
    DraftConflict,
    WorkshopDraft,
    managed_cuts,
    read_draft,
    save_draft,
    web_workshop,
)
from tools.export_blind_owner_review import render


def test_web_workshop_uses_only_validated_data_and_persists_append_only_review(tmp_path: Path):
    stamp = 1773619200
    cuts = tuple(
        ReviewCut(
            cut_sha256=f"{i:064x}",
            decision_label=stamp + 14400,
            candles=(Candle(time=stamp, open=3400, high=3405, low=3395, close=3400),),
            snapshot_sha256=("b" * 64,),
            input_sha256=("a" * 64,),
            h1_candles=(),
            h1_input_sha256=(),
            h1_status="INCOMPLETE",
            h1_method=None,
        )
        for i in range(10)
    )
    private_html = tmp_path / "synthetic-only.html"
    private_html.write_text(
        render(cuts).replace('"use strict";', 'window.privateFileCode = "untrusted";'),
        encoding="utf-8",
    )
    assert managed_cuts(private_html) == cuts
    database = tmp_path / "private-workshop.sqlite3"
    empty = read_draft(database, cuts)
    wrapped = web_workshop(cuts, empty)
    assert "privateFileCode" not in wrapped
    assert '/v1/workspace/owner-workshop/review.js"' in wrapped
    assert 'id="save-server"' in wrapped
    note = ReviewNote(
        record_id=uuid4(),
        cut_sha256=cuts[0].cut_sha256,
        cut_version=3,
        revision=1,
        supersedes=None,
        mode="INITIAL",
        recorded_utc=datetime(2026, 3, 17, tzinfo=UTC),
        as_of_label=stamp,
        revealed_until_label=stamp,
        assessment="INSUFFICIENT_DATA",
        locked_b=None,
        bos_h1_close_label=None,
        shortfall="H4_CONTEXT",
        note="<script>",
    )
    batch = ReviewNotes(
        schema_version=3,
        data_class="OWNER_REVIEW",
        seen_until={cuts[0].cut_sha256: stamp},
        notes=[note],
    )
    draft = WorkshopDraft(revision=0, batch=batch)
    assert save_draft(database, cuts, draft) == 1
    assert read_draft(database, cuts).batch == batch
    assert "\\u003cscript>" in web_workshop(cuts, read_draft(database, cuts))
    with pytest.raises(DraftConflict):
        save_draft(database, cuts, draft)
    with pytest.raises(ValueError, match="cannot be removed"):
        save_draft(database, cuts, WorkshopDraft(revision=1, batch=empty.batch))
    with TestClient(make_app(Settings(owner_workshop_file=private_html))) as client:
        assert client.get("/v1/workspace/owner-workshop/review").status_code == 403
        assert client.get("/v1/workspace/owner-workshop/review.js").status_code == 403
