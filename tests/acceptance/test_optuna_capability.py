from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request

from services.api import optuna_pilot
from services.api.workspace import pilot_availability


def _request(*, role=None, permissions=None, production=False):
    state = {"verified_role": role}
    if permissions is not None:
        state["managed_principal"] = ("synthetic-user", "analyst", frozenset(permissions))
    app = SimpleNamespace(
        state=SimpleNamespace(
            engine=object(), settings=SimpleNamespace(production_sessions=production)
        )
    )
    return Request({"type": "http", "app": app, "state": state})


def test_pilot_capability_matches_authorization_and_deployment(monkeypatch) -> None:
    monkeypatch.setattr(optuna_pilot, "runtime", lambda: Path("python"))
    assert pilot_availability(_request(role="owner")).model_dump() == {"grid": True, "rules": True}
    assert pilot_availability(_request(permissions={"optimization_execute"})).model_dump() == {
        "grid": True,
        "rules": False,
    }
    for request in (
        _request(role="owner", production=True),
        _request(role="viewer"),
        _request(permissions={"optimization"}),
    ):
        assert pilot_availability(request).model_dump() == {"grid": False, "rules": False}
    with pytest.raises(HTTPException) as error:
        pilot_availability(_request())
    assert error.value.status_code == 403
    monkeypatch.setattr(optuna_pilot, "runtime", lambda: None)
    assert not pilot_availability(_request(role="owner")).grid
