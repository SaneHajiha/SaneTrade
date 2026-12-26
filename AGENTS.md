# SaneTrade engineering instructions

- The sole governing specification is docs/master-plan/SaneTrade_Master_Plan_FA_v2.2.md. Use the Execution Plan for task IDs and dependencies, and the Review Report for history. Preserve the owner rules in §3 verbatim. Record conflicts in BLOCKERS.md.
- Advance by dependency, with owner approval to cross each gate. Use real evidence and PASS, FAIL, or BLOCKED. Keep PROJECT_STATE.md, TASK_TRACKER.md, NEXT_ACTIONS.md, BLOCKERS.md and HANDOFF.md current. Keep long logs in evidence directories.
- xChief only for operation and capture, initial instrument XAUUSD, Persian RTL. ADR-027 permits independent Errante comparison research subject to access and data-use approval. No trade submission or trade-check code before P9 and explicit owner ADR. Do not start real capture before the authorized gate and OQ-5.
- The owner's recorded conditional OQ-5 decision in ADR-014 allows private raw investor-session capture while A22 is BLOCKED. It does not approve any gate or any canonical DST-dependent output.
- Keep secrets out of source, Git, chat, logs, test fixtures and CI. Use strict host key verification. OS, firewall, permissions and destructive changes require owner approval.
- OPEN values have no default. Label synthetic data SYNTHETIC. Missing evidence yields null with a reason. NO_CANDIDATE is valid. AI cannot send orders, change an approved strategy, access secrets or holdout, or feed backtests. Execute backtests, Monte Carlo and optimization in software.
- Python 3.12 with uv, Ruff, mypy strict, pytest and Hypothesis. One causal deterministic pure strategy core. Integer ticks or Decimal for prices and UTC with event, availability and receipt timestamps.
- For each dependency record ADR, license, SBOM, version and hash. Database migrations must be reversible and tested. Use focused CX-tagged commits and independent software validation. Follow the active GitHub controls and the owner's explicit merge authorization under ADR-027.
- Run make bootstrap, make ci and make evidence GATE=G0-E. Prefer automation and scoped reads. Avoid sub-agents and unrelated rewrites.
