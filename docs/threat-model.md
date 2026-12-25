# DeployAI Threat Model & Security Controls

Untrusted user source archives and repository pushes are isolated before analysis, build execution, and deployment.

## Mitigations Implemented

| Threat | Mitigation | Implementation |
| --- | --- | --- |
| ZIP path traversal & symlinks | Normalize POSIX paths, reject `..`, root traversal, reserved Windows names, symlinks, and colliding casefold paths | `apps/api/app/analyzer.py`, `apps/api/app/build_files.py` |
| Archive bombs / oversized uploads | Enforce `20 MB` compressed archive limit, `25 MB` per-file cap, `100 MB` extracted limit, and `2,000` max entries | `apps/api/app/analyzer.py` |
| Malicious build scripts / host escape | Execute builds inside non-root, read-only `node:22-bookworm-slim` Docker containers (`--cap-drop=ALL`, `--security-opt=no-new-privileges`, `1 CPU`, `1 GiB RAM`, `128 PIDs`, `15m` timeout, no Docker socket or host mounts) | `apps/api/app/worker.py` |
| Arbitrary command injection | Only allow package manager install presets (`npm ci`/`install`, etc.), scripts existing in `package.json`, and safe workspace-relative output directories | `apps/api/app/build_config.py` |
| Cross-user data access | Every control-plane endpoint checks owner-scoped authorization (`owner_id = current_owner_id`) and Neon EdDSA JWT claims | `apps/api/app/auth.py`, `apps/api/app/main.py` |
| Secret leakage in DB or logs | Encrypt env vars, Cloudflare tokens, and webhook secrets at rest (`Fernet`); inject build vars via ephemeral `--env-file`; scrub tokens and env values (`[REDACTED]`) from logs; block runtime-hijack env keys (`NODE_OPTIONS`, `LD_PRELOAD`, `PATH`, newlines) | `apps/api/app/crypto.py`, `apps/api/app/build_files.py`, `apps/api/app/worker.py` |
| Webhook spoofing & replay | Verify `X-Hub-Signature-256` with `hmac.compare_digest` and reject replayed `X-GitHub-Delivery` IDs (`409`) | `apps/api/app/main.py`, `apps/api/app/storage.py` |
| Request floods & duplicate jobs | Sliding-window rate limiting (`429 RATE_LIMIT_EXCEEDED`) and `Idempotency-Key` deduplication across builds, deploys, and rollbacks | `apps/api/app/rate_limit.py`, `apps/api/app/main.py` |
| Prompt injection via README/logs | Groq receives only framework metadata and classified error signals (no source code or raw logs); AI proposals require allowlist validation + explicit human click | `apps/api/app/ai_assistant.py`, `apps/web/src/components/PipelineStepper.tsx` |
