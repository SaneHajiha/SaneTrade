# G0-E STRIDE

The panel and gateway receive browser input. The gateway crosses the application/database boundary. The future Windows bridge and notifier cross host and provider boundaries. The future AI gateway receives external content. Research holdout and development evidence have separate access rules.

| STRIDE | Asset and abuse case | Control | Verification |
|---|---|---|---|
| Spoofing | Browser pretends to be owner | G0-E panel and status endpoints bind to Core loopback. Protected route denies without a verified principal. Public exposure requires completed authentication and authorization. | HTTP and host binding probe, MT5 peer denial, API contract and A14 |
| Spoofing | Bridge impersonated | Read-only adapter now. Signed HTTPS and isolated credentials before deployment. | A44, A56 |
| Tampering | Parquet changed in storage | Digest, metadata checks, append-only partitions. | CX-022 and A55 |
| Tampering | Approval token replay or active strategy changed | Immutable versions, future one-shot scoped tokens. | A16, A25 |
| Repudiation | Database update or message delivery without proof | Transactional outbox and unique delivery keys. Audit chain in CX-017. | CX-016, A03 |
| Information disclosure | Investor password, DB DSN, API credentials or signing key in logs | SecretStr, redaction by construction, restricted scope, secret scan. DPAPI on bridge when authorized. | A14 |
| Information disclosure | Notifier leaks account data or bot token | Minimal payload, short-lived detail link and separate token. | A52 |
| Information disclosure | AI sees holdout, external input requests secrets | Read-only typed gateway with isolation and input controls. | A12, A24, A51 |
| Denial of service | Requests saturate API or poison jobs block the queue | Bounded local API limiter, health and readiness, retry limits and dead-letter state. | CX-014, CX-016 |
| Elevation of privilege | Researcher or automated system places orders | No order route or trading adapter in G0-E; future separate execution identity and risk gate. | A12, A25, A56 |

## Required development controls

| Boundary | Development control | Verification and later gate |
|---|---|---|
| Core to MT5 | Neither host deploys a bridge listener at G0-E. Core app binds only to localhost. Database traffic is isolated inside the database network. Existing management access stays under owner control. | Runtime port and network inspection and negative checks from MT5 for the app, database and Docker API. Before ingestion, allow only the approved MT5 peer and direction on a dedicated HTTPS endpoint. |
| PostgreSQL | Core deployment publishes no PostgreSQL port and mounts the DB password file to API and database only. Development CI instances may bind a separate disposable DB to localhost. | Compose and Docker runtime inspection, local API readiness and MT5 connectivity denial. |
| Docker Socket | Local root-owned Unix socket, no TCP daemon and no socket mounts. Do not grant the service or bridge membership in the Docker group. API runs as non-root with all capabilities dropped and a read-only root filesystem. | Socket mode and listener checks, Compose isolation tests and inspection of Docker group membership. |
| Bridge authentication | Deny access until verified role and signed peer identity exist. Bridge credentials stay on MT5, and a distinct read-only identity is required before connecting to the demo. | API denial with spoofed role, read-only AST guard and no listener at G0-E. Verify certificate identity, replay, revoked identity and source allowlist before G1 recording. |
| Disk pressure and tick continuity | Bound container logs. Lake writer supports a configured free-space reserve and propagates write failures without publishing a manifest. Never advance the future recorder watermark on failed storage. | Inject low free space and ENOSPC in tests. Recorder recovery, gaps, replay and watermark resumption remain full A54 acceptance at G1. |
| Backup and recovery | Validate a restricted PostgreSQL dump by restoring it to a disposable database and comparing the migration revision and role rows. | Core restore drill. Encrypted independent storage, retention, full lake restore and recovery objectives remain A37/G7. |
| AI and secrets | No AI service, secret mount for AI, holdout feed, outbound AI tool or model access at G0-E. Core deploys only API and database. | Compose secret-scope tests and restricted build context. Future A12/A24/A51 must verify separate identities, an allowlist and denial of secret/holdout access. |

Owner conditionally accepted the development model and required these controls before G0-E closure.
