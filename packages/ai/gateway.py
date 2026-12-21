"""Provider-independent advisory inference. It has no trading or secret capability."""

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from time import monotonic
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from packages.data.content_policy import private_content
from packages.data.timebase import utc

type AdvisoryRole = Literal[
    "evidence",
    "owner",
    "smc",
    "technical",
    "volatility",
    "macro",
    "news",
    "gold",
    "order_flow",
    "bull",
    "bear",
    "quant",
    "researcher",
    "optimizer",
    "risk_explainer",
    "critic",
    "judge",
    "summary",
]
type Topic = Literal[
    "general",
    "owner",
    "structure",
    "technical",
    "volatility",
    "macro",
    "news",
    "gold",
    "order_flow_proxy",
    "risk",
    "research",
    "autopsy",
]


@dataclass(frozen=True)
class Evidence:
    key: str
    available_at: datetime
    text: str
    source: Literal["SYNTHETIC", "PUBLIC"]
    topic: Topic = "general"

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-zA-Z0-9._-]{1,48}", self.key) or len(self.text) > 4000:
            raise ValueError("Invalid evidence envelope")
        if private_content(self.text) or re.search(r"(?i)(?:^|[_.-])holdout(?:$|[_.-])", self.key):
            raise ValueError("Restricted evidence")
        if self.source not in ("SYNTHETIC", "PUBLIC"):
            raise ValueError("The advisory gateway accepts only public or synthetic evidence")
        object.__setattr__(self, "available_at", utc(self.available_at))


@dataclass(frozen=True)
class Prompt:
    version: str
    sha256: str
    text: str

    def __post_init__(self) -> None:
        if not self.version or len(self.text) > 6000 or private_content(self.text):
            raise ValueError("Invalid prompt registry entry")
        if self.sha256 != hashlib.sha256(self.text.encode()).hexdigest():
            raise ValueError("Prompt fingerprint does not match the registry")


@dataclass(frozen=True)
class Policy:
    model: str
    model_digest: str
    limit_cost: Decimal
    max_cost_per_call: Decimal
    output_limit: int
    timeout_seconds: float

    def __post_init__(self) -> None:
        if (
            not self.model
            or not re.fullmatch(r"[a-f0-9]{64}", self.model_digest)
            or not self.limit_cost.is_finite()
            or not self.max_cost_per_call.is_finite()
            or not 0 <= self.max_cost_per_call <= self.limit_cost
            or not 1 <= self.output_limit <= 4096
            or not 0 < self.timeout_seconds <= 60
        ):
            raise ValueError("An exact model identity and bounded budget are required")


@dataclass(frozen=True)
class Request:
    model: str
    model_digest: str
    prompt_version: str
    instruction: str
    evidence: tuple[Evidence, ...]
    role: AdvisoryRole
    max_output: int
    deadline: float
    max_cost: Decimal
    reaction: tuple[str, ...] = ()


@dataclass(frozen=True)
class Completion:
    text: str
    model_digest: str
    cost: Decimal
    input_tokens: int | None = None
    output_tokens: int | None = None


class Provider(Protocol):
    def __call__(self, request: Request) -> Completion: ...


class Advisory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stance: Literal["bull", "bear", "neutral", "abstain"]
    statement_fa: str = Field(min_length=1, max_length=1500)
    evidence_ids: tuple[str, ...] = Field(max_length=16)


@dataclass(frozen=True)
class Record:
    status: Literal["VALID", "INVALID", "DEGRADED", "BUDGET", "ABSTAIN"]
    role: AdvisoryRole
    prompt_digest: str
    model_digest: str
    cost: Decimal
    advisory: Advisory | None = None
    prompt_version: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


def advise(
    *,
    provider: Provider,
    policy: Policy,
    prompt: Prompt,
    evidence: tuple[Evidence, ...],
    through: datetime,
    role: AdvisoryRole,
    used_cost: Decimal,
    reaction: tuple[str, ...] = (),
    clock: Callable[[], float] = monotonic,
) -> Record:
    def record(
        status: Literal["VALID", "INVALID", "DEGRADED", "BUDGET", "ABSTAIN"],
        cost: Decimal = Decimal(0),
        opinion: Advisory | None = None,
        usage: tuple[int | None, int | None] = (None, None),
    ) -> Record:
        return Record(
            status, role, prompt.sha256, policy.model_digest, cost, opinion, prompt.version, *usage
        )

    if not used_cost.is_finite() or used_cost < 0:
        raise ValueError("Invalid advisory budget ledger")
    if used_cost + policy.max_cost_per_call > policy.limit_cost:
        return record("BUDGET")
    cutoff = utc(through)
    known = tuple(item for item in evidence if item.available_at <= cutoff)
    if not known:
        return record("ABSTAIN")
    if len(known) > 16 or len({item.key for item in known}) != len(known):
        raise ValueError("Unbounded or ambiguous evidence inputs")
    if reaction and (
        role not in ("critic", "judge")
        or len(reaction) != 2
        or not all(
            re.fullmatch(side + r":(?:bull|bear|neutral|abstain)", item)
            for side, item in zip(("bull", "bear"), reaction, strict=True)
        )
    ):
        raise ValueError("Only bounded categorical opinions can enter the second round")
    deadline = clock() + policy.timeout_seconds
    try:
        reply = provider(
            Request(
                policy.model,
                policy.model_digest,
                prompt.version,
                prompt.text,
                known,
                role,
                policy.output_limit,
                deadline,
                policy.max_cost_per_call,
                reaction,
            )
        )
    except (TimeoutError, OSError):
        return record("DEGRADED")
    if not reply.cost.is_finite() or reply.cost < 0:
        return record("INVALID")
    usage = (reply.input_tokens, reply.output_tokens)
    if any(value is not None and (type(value) is not int or value < 0) for value in usage):
        return record("INVALID", reply.cost)
    if reply.output_tokens is not None and reply.output_tokens > policy.output_limit:
        return record("INVALID", reply.cost, usage=usage)
    if reply.cost > policy.max_cost_per_call or clock() > deadline:
        return record("DEGRADED", reply.cost, usage=usage)
    if reply.model_digest != policy.model_digest or len(reply.text.encode()) > 8192:
        return record("INVALID", reply.cost, usage=usage)
    try:
        opinion = Advisory.model_validate_json(reply.text)
    except ValidationError:
        return record("INVALID", reply.cost, usage=usage)
    if (
        (opinion.stance != "abstain" and not opinion.evidence_ids)
        or len(set(opinion.evidence_ids)) != len(opinion.evidence_ids)
        or not set(opinion.evidence_ids).issubset({item.key for item in known})
        or not opinion.statement_fa.strip()
        or private_content(opinion.statement_fa)
        or re.search(r"[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]", opinion.statement_fa)
    ):
        return record("INVALID", reply.cost, usage=usage)
    return record("VALID", reply.cost, opinion, usage)
