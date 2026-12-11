# DeployAI

DeployAI is an AI-assisted CI/CD platform. This repository implements local project analysis, AI summaries and build diagnosis, isolated builds, and Cloudflare Pages deployments.

## Current milestone

- Create projects and upload ZIP files through the dashboard.
- Import source archives from public GitHub repositories and an optional branch; imported code is analyzed but never built automatically.
- Validate ZIP paths, file counts, compressed/uncompressed sizes, and compression ratios before storing them.
- Detect static HTML (including an alternate `.html` entry filename), React + Vite, and Next.js projects configured for static export.
- Review the detected install/build plan and optionally select a test script.
- Queue builds in SQLite; persist attempts, stage statuses, sanitized logs, and outcomes.
- Build Node.js projects in disposable Docker containers with a non-root user, read-only container root, no Docker socket or host credential mounts, and CPU, memory, process, and time limits.
- Validate and download a bounded ZIP of build output. Environment files, dependency directories, and unsafe paths are excluded or rejected.
- Static HTML projects do not execute code and can produce an artifact without Docker.
- Generate project summaries and failed-build suggestions with local Ollama or hosted Groq. AI suggestions are advisory and never modify source code or run commands.
- Deploy a successful build to a Cloudflare Pages production URL, creating the Pages project when needed, or deploy a preview to the `deployai-preview` branch of an existing project.

**Builds and deployments require trust and caution.** A build executes project scripts and dependency install hooks. The container has outbound network access so dependencies can be downloaded; egress is not restricted to package registries. Docker shares the host kernel. Local mode is unauthenticated and must stay bound to localhost. Neon Auth adds login and owner-scoped API access, but does not make user-controlled builds safe for public hosting; run one worker and do not accept public builds yet. Production deployments publish a public website; only deploy projects you trust.

## Run locally

Requirements: Python 3.10+, Node.js 20.9+, npm, and Docker Desktop with its engine running for Node.js builds.

Open **three PowerShell terminals** from the repository root.

The API and worker load local settings from the repository-root `.env` file. If it is missing, copy `.env.example` to `.env`. The real `.env` is ignored by Git; use it for optional AI and Cloudflare settings. The dashboard uses `http://127.0.0.1:8000` by default, so no frontend environment setting is required for this setup.

Terminal 1 — API:

```powershell
cd apps\api
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Terminal 2 — build worker:

```powershell
cd apps\api
python -m app.worker
```

Run only one worker. It polls the local SQLite build and deployment queues. The first Node.js build may need to download the `node:22-bookworm-slim` image.

Terminal 3 — dashboard:

```powershell
cd apps\web
npm install
npm run dev
```

Open http://localhost:3000. The API health check is at http://127.0.0.1:8000/health and its interactive API documentation is at http://127.0.0.1:8000/docs. Local mode uses a single fixed development owner and does not authenticate users; bind services to localhost only.

Set `DEPLOYAI_DATA_DIR` in `.env` if you want to change the database, uploaded ZIPs, immutable per-build source snapshots, workspaces, and build artifacts location; use an absolute path and leave it blank to use `apps/api/data`. Both API and worker must use the same directory. ZIP uploads are limited to 20 MB; individual files to 25 MB; total extracted contents to 100 MB; and an archive to 2,000 entries. Each build container is limited to 1 CPU, 1 GiB RAM with no additional swap, 128 processes, and 15 minutes; the worker enforces a 2 GiB/50,000-entry workspace limit and a 100 MB artifact limit. Source snapshots, logs, and successful artifacts are retained in local storage, so disk usage accumulates until the data directory is manually cleaned.

## Configure managed accounts

The app supports optional Neon Managed Auth with Postgres-backed project ownership. This repository does not provision a Neon project or migrate existing SQLite projects.

1. Create a Neon project in an AWS region and enable Managed Auth for its branch. Keep `DATABASE_URL` pooled where available. Managed Auth cannot be enabled on projects using IP Allow or Private Networking.
2. The Neon settings are stored in the repository-root `.env`, alongside your other existing settings. The Neon CLI updates only Neon-managed values; it preserves unrelated lines. The expected values are:

   ```env
   DATABASE_URL=postgresql://...
   DEPLOYAI_AUTH_MODE=neon
   NEON_AUTH_BASE_URL=https://your-neon-auth-url.neon.tech
   NEON_AUTH_JWKS_URL=
   NEON_AUTH_COOKIE_SECRET=replace-with-at-least-32-random-characters
   NEXT_PUBLIC_API_URL=https://your-api.example
   DEPLOYAI_WEB_ORIGINS=http://localhost:3000,https://your-app.example
   ```

   `NEON_AUTH_JWKS_URL` can be left blank to use the standard JWKS endpoint derived from `NEON_AUTH_BASE_URL`. Set `NEXT_PUBLIC_API_URL` to the public API origin when the web app and API are hosted separately; leave it blank for the local default. Generate a unique cookie secret and keep all credentials out of Git and chat. The Neon CLI can write the Neon-managed values to `.env`; the cookie secret is generated locally.
3. Restart the API and web app. Create an account at `/auth`; signed-in requests carry a Neon JWT to the API, which verifies the signature, issuer, audience, and expiry before applying owner-scoped access. Local SQLite data is not copied into Postgres.

This is an authentication and ownership foundation, not a public hosting launch. Uploaded sources, build workspaces, and artifacts still use local disk and need durable shared storage for multi-host deployment. Builds still execute user-controlled scripts in Docker with unrestricted outbound network access and a shared host kernel. Stronger isolation, abuse controls, durable storage, deployment credential design, and a security review are required before accepting public users or builds.

## Configure Cloudflare Pages deployments

1. Install the pinned Wrangler CLI globally before configuring credentials:

   ```powershell
   npm install --global wrangler@4.172.1
   ```

2. Create a Cloudflare API token restricted to the account and **Pages: Edit** (Pages Write) permission. Find the account ID in the Cloudflare dashboard.
3. Edit the repository-root `.env` file and fill in the Cloudflare token and account ID values. Both the API and worker load this same file automatically when they start. The account ID is a 32-character hexadecimal value.

   The `.env` file is plain text on your computer. It is ignored by Git, but anyone with access to your computer can read it. Keep it private and do not paste its contents into chat or commit it. The credentials are not stored in DeployAI's database or sent to the browser; they are passed to the local Wrangler process.
4. Restart the API and worker after editing `.env`. The dashboard should report that Cloudflare Pages deployments are ready.
5. After a successful build, enter a lowercase Pages site name and choose **Production**. DeployAI creates that Pages project if it does not exist, deploys to its configured production branch (or creates it with `main`), and displays the stable public `*.pages.dev` URL. This publishes the current build to the production site.
6. To test without replacing the production site, select **Preview**. DeployAI creates the Pages project if needed and deploys to the `deployai-preview` branch.

The public URL can be opened directly in any browser. Search engines do not necessarily list a new website immediately; indexing is controlled by the search engine and can require submitting the site in its webmaster tools.

## Configure AI assistance

Choose **Ollama** in the dashboard to use a model on your computer. Install Ollama, then run:

```powershell
ollama pull llama3.2
```

The API connects to Ollama at `127.0.0.1:11434`. To use another installed model, change `DEPLOYAI_OLLAMA_MODEL` in the root `.env`.

To use hosted Groq instead, create an API key in the [Groq console](https://console.groq.com/keys), add it to the root `.env` without quotes, and restart the API:

```env
DEPLOYAI_GROQ_API_KEY=your_groq_api_key
```

The default Groq model is `llama-3.3-70b-versatile`; set `DEPLOYAI_GROQ_MODEL` if you want a different supported model. AI requests start only when you click a summary or diagnosis button. Groq receives framework/build metadata and classified error categories, **not uploaded source code or raw build logs**. Ollama receives sanitized build logs locally. Responses are suggestions only; DeployAI does not apply changes or execute AI-generated commands. Hosted usage may be subject to Groq account limits or charges.

## Import a public GitHub repository

When creating a project, enter a public repository URL such as `https://github.com/owner/repository`. Leave the branch blank to use the repository's default branch, or enter a branch name. GitHub imports are restricted to `github.com` repository URLs and public repositories; private-repository OAuth and webhooks are not included. The archive is limited to 20 MB and undergoes the same ZIP validation and analysis as an uploaded file. Importing does not start a build. DeployAI recognizes a single `.html` entry in a nested project folder and adds it as `index.html` in the build artifact, so a site such as `Newyear.html` loads from the deployed root URL without renaming the original file.

## Try a build

1. In the dashboard, create a project from a ZIP or public GitHub repository containing a supported static HTML, React + Vite, or statically exported Next.js project.
2. Review and save the install command, build script, optional test script, and output directory.
3. Start Docker Desktop and the API, worker, and web app.
4. Choose **Build project**. Follow the queued/running stages and inspect logs or errors.
5. On success, download the build artifact ZIP or enter a Cloudflare Pages site name and deploy to production or preview.

The worker performs static-file copies without Docker because no uploaded code needs to execute. Node.js projects require a reachable Docker Engine.

## Tests and checks

```powershell
cd apps\api
python -m unittest discover -s tests -v
```

```powershell
cd apps\web
npm run build
npm audit
```

## Remaining roadmap

1. Deploy managed accounts and Postgres in a hosted environment; add durable shared object storage for sources and artifacts.
2. Harden public builds with stronger worker isolation, resource and egress controls, abuse limits, and a security review.
3. Private-repository OAuth, GitHub webhooks, custom domains, and user-managed deployment providers.

Authentication and owner-based API authorization are implemented, but public multi-user builds remain unsupported until the remaining security and storage work is complete.
