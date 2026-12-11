# G0-E development and rollback

Use Python 3.12 with uv, Node 24, GNU Make, Docker with the Compose plugin, and libpq for drivers using the system client. Run make bootstrap. Use an owner-provisioned SOPS+age file for development secret injection. The Settings model consumes SANETRADE_DATABASE_URL as a SecretStr. SOPS can run an authorized command with the encrypted environment loaded through exec-env. For the Compose path, place the development DB password in an owner-protected file outside the repository and give only its path as SANETRADE_DB_PASSWORD_FILE. A one-line random password can be generated for a disposable database. Do not copy production credentials onto a development target.

Run `bash infra/dev.sh setup`, then `bash infra/dev.sh up`. Bind the API to loopback with `SANETRADE_STATIC_DIR=apps/web/dist uv run --locked uvicorn services.api.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers`. The process and DB status are available at `/health` and `/ready`. The panel loads from the same origin. Run `make ci` with a separate disposable PostgreSQL DSN in `SANETRADE_TEST_DATABASE_URL`. Install the Playwright browser with `npx playwright install chromium` from apps/web. Run `make evidence GATE=G0-E` after CI.

For SOPS-backed development, run `SANETRADE_SOPS_FILE=/path/to/encrypted.env bash infra/sops-dev.sh serve`. The command `uv run --locked python -m tools.sops_probe` checks encryption, child environment injection and masking using a disposable age identity. It takes explicit `--sops` and `--age-keygen` paths if the tools are outside PATH.

For rollback, stop the API and run bash infra/dev.sh stop. This retains the database volume. Revert to the preceding Git revision and run setup again. The downgrade test creates and removes only its disposable schema. Back up persistent data before any production schema rollback.

## Core development deployment

Install Docker Engine and Compose from signed Ubuntu packages. Use a clean Git archive under /opt/sanetrade-dev/releases for SANETRADE_REVISION, and a password file in an administrator-only directory outside the release. The containing directories use mode 0700. The Docker secret file is readable by the UID 10001 API inside its container. Its contents are generated on the host and never copied with the release.

Run bash infra/core.sh up to build the tagged image, start PostgreSQL, apply Alembic and start the panel. Set SANETRADE_MT5_PEER to the approved peer address and run bash infra/core.sh verify for source, socket, network and HTTP checks. Run bash infra/core.sh backup-drill to verify a temporary PostgreSQL dump and a disposable restore. G0-E leaves the panel on Core loopback, uses a dedicated Docker project and publishes no PostgreSQL port.

To roll back application code, select the preceding Git revision and corresponding release directory, set SANETRADE_REVISION to that commit, and run bash infra/core.sh up then bash infra/core.sh verify. A schema incompatibility requires an approved restore plan before rollback. To stop the development services while retaining data, run bash infra/core.sh stop.
