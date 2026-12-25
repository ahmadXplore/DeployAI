# DeployAI System Architecture

DeployAI separates its control plane from its untrusted build execution plane and external hosting adapters.

## Logical Components

1. **Web Dashboard (`apps/web`, Next.js 16 + TypeScript)**
   - Authenticates workspace sessions via Neon Managed Auth (EdDSA JWT + `20m` idle auto-lock) or runs in local development mode (`DEPLOYAI_AUTH_MODE=local`).
   - Sends owner-scoped API requests with Bearer tokens and `Idempotency-Key` headers for build, deploy, and rollback mutations.

2. **Control Plane (`apps/api/app/main.py`, FastAPI)**
   - Handles project lifecycle, ZIP validation, public GitHub import, allowlisted build plan configuration, signed GitHub webhooks (`X-Hub-Signature-256`), encrypted environment variable management, BYO Cloudflare connections, custom domains, rate limiting, and audit events.
   - Never runs user build scripts on the API server.

3. **Persistence & Secrets (`apps/api/app/storage.py`, `apps/api/app/crypto.py`)**
   - Supports PostgreSQL (`DATABASE_URL`) and local SQLite (`DATA_DIR/deployai.sqlite3`).
   - Encrypts project environment variables, BYO Cloudflare tokens, and GitHub webhook secrets at rest using Fernet symmetric encryption (`DEPLOYAI_ENCRYPTION_KEY` or `DATA_DIR/.encryption.key`).

4. **Execution Worker (`apps/api/app/worker.py`)**
   - Polls queued builds and deployments from the shared database.
   - Executes Node.js builds (`npm`, `pnpm`, `yarn`) inside disposable `node:22-bookworm-slim` containers constrained to `1` CPU, `1 GiB` RAM (no swap), `128` PIDs, read-only root filesystem, dropped Linux capabilities, non-root `node` user, and a `15m` wall-clock timeout.
   - Injects project build secrets via temporary host-side `--env-file` deleted in `finally:`, and scrubs all secrets from captured logs.

5. **Deployment & Verification (`apps/api/app/cloudflare.py`)**
   - `DeploymentProvider` / `CloudflarePagesProvider` deploys verified output artifacts via Wrangler CLI and Cloudflare Pages APIs using owner BYO credentials when configured or server credentials as fallback.
   - Runs post-deploy HTTP verification (`verify_deployment_url`) and supports one-click rollback and live site deletion.

6. **Advisory AI (`apps/api/app/ai_assistant.py`)**
   - Supports local Ollama (`127.0.0.1:11434`) and hosted Groq (`openai/gpt-oss-120b`).
   - Never executes shell commands or modifies files directly; proposed config fixes are validated via `validate_config` and require explicit owner approval.
