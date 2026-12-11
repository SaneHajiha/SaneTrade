UV ?= uv
GATE ?= G0-E
.PHONY: bootstrap lint typecheck test ci evidence
bootstrap:
	$(UV) sync --locked
	npm --prefix apps/web ci
lint:
	$(UV) run --locked ruff check
	$(UV) run --locked ruff format --check
typecheck:
	$(UV) run --locked mypy
	npm --prefix apps/web run typecheck
test:
	$(UV) run --locked pytest
ci:
	$(UV) run --locked python -m tools.ci --gate $(GATE)
evidence:
	$(UV) run --locked python -m tools.evidence --gate $(GATE)
