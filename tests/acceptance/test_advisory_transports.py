import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from time import monotonic
from uuid import UUID

import pytest
from pydantic import SecretStr

from packages.ai import providers
from packages.ai.gateway import Completion, Evidence, Policy, Request
from packages.ai.roles import ROLES, route
from services.api.notifications import Bale

NOW = datetime(2026, 3, 16, tzinfo=UTC)
REPLY = json.dumps({"stance": "neutral", "statement_fa": "شاهد مصنوعی", "evidence_ids": ["one"]})


def test_routes_sixteen_roles_without_sharing_future_or_other_panel():
    assert len(ROLES) == len({role.id for role in ROLES}) == 16
    fields = (
        Evidence("one", NOW, "demo", "SYNTHETIC", "structure"),
        Evidence("research", NOW, "demo", "SYNTHETIC", "research"),
        Evidence("future", NOW + timedelta(days=1), "demo", "PUBLIC", "structure"),
    )
    calls = []

    def provider(request):
        calls.append(request)
        stance = {"bull": "bull", "bear": "bear"}.get(request.role, "neutral")
        body = json.dumps(
            {"stance": stance, "statement_fa": "نمونه", "evidence_ids": [request.evidence[0].key]}
        )
        return Completion(body, request.model_digest, Decimal(0))

    policy = Policy("example", "a" * 64, Decimal(0), Decimal(0), 128, 5)
    options = dict(through=NOW, max_latency_seconds=5, news_near=False, volatility_high=False)
    live = route(provider, policy, fields, panel="live", **options)
    assert live.rounds == 2 and live.agreement == "disagreement"
    assert {r.role for r in calls if r.reaction} == {"critic", "judge"}
    assert {item.key for r in calls for item in r.evidence} == {"one"}
    assert "owner" in live.inactive
    calls.clear()
    lab = route(provider, policy, fields, panel="research", **options)
    assert lab.rounds == 1
    assert {r.role for r in calls} == {"quant", "researcher", "optimizer"}
    assert {item.key for r in calls for item in r.evidence} == {"research"}
    with pytest.raises(ValueError):
        Evidence("holdout", NOW, "private", "HOLDOUT")


def test_pinned_provider_adapters_use_mock_transport_only(monkeypatch):
    digest = hashlib.sha256(b"example-rev").hexdigest()
    req = Request(
        "example-rev",
        digest,
        "v1",
        "advice only",
        (Evidence("one", NOW, "sample", "SYNTHETIC"),),
        "critic",
        120,
        monotonic() + 10,
        Decimal(1),
    )
    seen = []

    def transport(connection, method, path, **options):
        seen.append((connection.host, path))
        if path == "/api/tags":
            return {"models": [{"model": req.model, "digest": digest}]}
        if path == "/api/chat":
            return {
                "model": req.model,
                "done": True,
                "message": {"content": REPLY},
                "prompt_eval_count": 8,
                "eval_count": 6,
            }
        return {
            "model": req.model,
            "usage": {"prompt_tokens": 20, "completion_tokens": 10},
            "choices": [{"message": {"content": REPLY}}],
        }

    monkeypatch.setattr(providers, "_exchange", transport)
    local = providers.Ollama()(req)
    assert local.cost == 0 and (local.input_tokens, local.output_tokens) == (8, 6)
    api = providers.MeteredAPI(lambda: SecretStr("mock"), Decimal(".0001"), Decimal(".0001"))
    with pytest.raises(OSError, match="disabled"):
        api(req)
    enabled = providers.MeteredAPI(api.key, api.input_rate, api.output_rate, enabled=True)
    remote = enabled(req)
    assert remote.cost == Decimal(".003") and (remote.input_tokens, remote.output_tokens) == (
        20,
        10,
    )
    assert seen == [
        ("127.0.0.1", "/api/tags"),
        ("127.0.0.1", "/api/chat"),
        ("api.openai.com", "/v1/chat/completions"),
    ]


def test_bale_sends_typed_mock_and_polls_only_allowlisted_chat():
    captured = []

    def mock(path, body):
        captured.append((path.rsplit("/", 1)[-1], body))
        if path.endswith("sendMessage"):
            return {"ok": True, "result": {"message_id": 7}}
        return {
            "ok": True,
            "result": [
                {"update_id": 10, "message": {"chat": {"id": 12}, "text": "ignored"}},
                {"update_id": 11, "message": {"chat": {"id": 99}}},
            ],
        }

    key = lambda: SecretStr("unit:synthetic")  # noqa: E731
    incident = UUID(int=1)
    with pytest.raises(OSError, match="disabled"):
        Bale(key, 12, request=mock).send(incident, "CAPTURE_STALE", created=NOW, now=NOW)
    driver = Bale(key, 12, True, mock)
    assert driver.send(incident, "CAPTURE_STALE", created=NOW, now=NOW) == 7
    assert driver.poll(10) == (12, (10,))
    assert len(captured) == 2 and len(captured[0][1]["text"]) <= 4096
    with pytest.raises(ValueError, match="expired"):
        driver.send(incident, "CAPTURE_STALE", created=NOW, now=NOW + timedelta(minutes=6))


def test_synthetic_local_context_limit_precedes_transport(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("No network calls for oversized inputs")

    monkeypatch.setattr(providers, "_exchange", forbidden)
    request = Request(
        "fixture",
        "b" * 64,
        "v1",
        "a" * 1800,
        (Evidence("one", NOW, "data", "SYNTHETIC"),),
        "bear",
        256,
        monotonic() + 1,
        Decimal(0),
    )
    with pytest.raises(OSError, match="budget"):
        providers.Ollama()(request)


def test_pinned_remote_rejects_non_global_dns_before_creating_a_socket(monkeypatch):
    address = ("192.0.2.1", 443)
    monkeypatch.setattr(
        providers.socket, "getaddrinfo", lambda *_args, **_kw: [(2, 1, 6, "", address)]
    )
    monkeypatch.setattr(
        providers.socket,
        "create_connection",
        lambda *_args, **_kw: pytest.fail("No unapproved network destination should open"),
    )
    connection = providers.PinnedHTTPS(timeout=1)
    assert connection.host == providers.REMOTE
    with pytest.raises(OSError, match="exclusively to global"):
        connection.connect()


def test_thousand_contexts_route_deterministically_and_abstain_without_admitted_evidence():
    topics = (
        "structure",
        "risk",
        "news",
        "volatility",
        "technical",
        "research",
        "autopsy",
        "macro",
        "gold",
        "order_flow_proxy",
    )
    policy = Policy("fixture", "a" * 64, Decimal(0), Decimal(0), 128, 5)
    future = Evidence("future-fixture", NOW + timedelta(days=1), "fixture", "SYNTHETIC", "research")
    for mask in range(1000):
        evidence = tuple(
            Evidence(f"sample-{i}", NOW, "fixture", "SYNTHETIC", topic)
            for i, topic in enumerate(topics)
            if mask & (1 << i)
        )
        panel = "live" if mask % 2 else "research"
        options = dict(
            through=NOW,
            max_latency_seconds=5,
            news_near=bool(mask & 4),
            volatility_high=bool(mask & 8),
            panel=panel,
            clock=lambda: 0.0,
        )
        calls = []
        allowed = {role.id: set(role.topics) for role in ROLES if role.panel == panel}

        def mock(request, calls=calls, allowed=allowed):
            keys = tuple(item.key for item in request.evidence)
            calls.append((request.role, keys))
            assert "future-fixture" not in keys
            assert all(item.topic in allowed[request.role] for item in request.evidence)
            body = json.dumps({"stance": "neutral", "statement_fa": "نمونه", "evidence_ids": keys})
            return Completion(body, request.model_digest, Decimal(0))

        first = route(mock, policy, (*evidence, future), **options)
        first_calls = tuple(calls)
        calls.clear()
        second = route(mock, policy, (*evidence, future), **options)
        assert (first.inactive, first.rounds, first.agreement, first.cost) == (
            second.inactive,
            second.rounds,
            second.agreement,
            second.cost,
        )
        assert tuple(calls) == first_calls
        if not any(
            item.topic in accepted_topics
            for item in evidence
            for accepted_topics in allowed.values()
        ):
            assert not calls and not first.runs and first.agreement == "insufficient"
    with pytest.raises(ValueError, match="only public or synthetic"):
        Evidence("restricted-fixture", NOW, "fixture", "HOLDOUT", "research")
