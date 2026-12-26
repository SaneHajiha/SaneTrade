"""Exercise the advisory gateway against a bounded local engineering model."""

import argparse
import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from time import monotonic

from packages.ai.gateway import Evidence, Policy, advise
from packages.ai.providers import Ollama
from packages.ai.roles import ROLES, prompt_for


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-digest", required=True)
    args = parser.parse_args()
    provider = Ollama()
    policy = Policy("qwen3:1.7b", args.model_digest, Decimal(0), Decimal(0), 160, 30)
    now = datetime.now(UTC)
    results = []
    for role in ROLES:
        items = tuple(
            Evidence(
                f"synthetic-{topic}",
                now - timedelta(seconds=1),
                "شاهد ساختگی برای آزمون مهندسی؛ اطلاعات برای تصمیم معاملاتی کافی نیست.",
                "SYNTHETIC",
                topic,
            )
            for topic in role.topics
        )
        start = monotonic()
        result = advise(
            provider=provider,
            policy=policy,
            prompt=prompt_for(role),
            evidence=items,
            through=now,
            role=role.id,
            used_cost=Decimal(0),
        )
        results.append(
            {
                "role": role.id,
                "seconds": round(monotonic() - start, 3),
                "status": result.status,
                "persian_script": bool(
                    result.advisory and re.search("[آ-ی]", result.advisory.statement_fa)
                ),
                "evidence_cited": bool(result.advisory and result.advisory.evidence_ids),
            }
        )
    print(
        json.dumps(
            {
                "phase": "ENGINEERING_SYNTHETIC",
                "model": policy.model,
                "model_digest": policy.model_digest,
                "context_tokens": 2048,
                "results": results,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
