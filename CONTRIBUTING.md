# Development

Start with AGENTS.md. Work in dependency order and use CX-tagged commits. Run make bootstrap and make ci, then collect evidence with make evidence GATE=G0-E. Include the commit, test logs, any schema changes and rollback instructions in the review.

Record the technical verification against the exact head and base before integration. ADR-030 governs delegated review. Preserve required CI, branch protection and independently required evidence.
