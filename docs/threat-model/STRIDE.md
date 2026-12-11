# G0-E STRIDE

The panel and gateway receive browser input. The gateway crosses the application/database boundary. The future Windows bridge and notifier cross host and provider boundaries. The future AI gateway receives external content. Research holdout and development evidence have separate access rules.

| STRIDE | Asset and abuse case | Control | Verification |
|---|---|---|---|
| Spoofing | Browser pretends to be owner | G0-E exposes health only. Protected route denies without a principal. Introduce MFA in G1. | API contract and A14 |
| Spoofing | Bridge impersonated | Read-only adapter now. Signed HTTPS and isolated credentials before deployment. | A44, A56 |
| Tampering | Parquet changed in storage | Digest, metadata checks, append-only partitions. | CX-022 and A55 |
| Tampering | Approval token replay or active strategy changed | Immutable versions, future one-shot scoped tokens. | A16, A25 |
| Repudiation | Database update or message delivery without proof | Transactional outbox and unique delivery keys. Audit chain in CX-017. | CX-016, A03 |
| Information disclosure | Investor password, DB DSN, API credentials or signing key in logs | SecretStr, redaction by construction, restricted scope, secret scan. DPAPI on bridge when authorized. | A14 |
| Information disclosure | Notifier leaks account data or bot token | Minimal payload, short-lived detail link and separate token. | A52 |
| Information disclosure | AI sees holdout, external input requests secrets | Read-only typed gateway with isolation and input controls. | A12, A24, A51 |
| Denial of service | Requests saturate API or poison jobs block the queue | Bounded local API limiter, health and readiness, retry limits and dead-letter state. | CX-014, CX-016 |
| Elevation of privilege | Researcher or automated system places orders | No order route or trading adapter in G0-E; future separate execution identity and risk gate. | A12, A25, A56 |

Owner review pending.
