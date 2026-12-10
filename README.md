# DeployAI

DeployAI is an AI-assisted CI/CD platform. This repository implements local project analysis, AI summaries and build diagnosis, isolated builds, and optional Cloudflare Pages preview deployment.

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
- Deploy successful build artifacts to an existing Cloudflare Pages project as a preview on the `deployai-preview` branch.

**Builds and deployments require trust and caution.** A build executes project scripts and dependency install hooks. The container has outbound network access so dependencies can be downloaded; egress is not restricted to package registries. Docker shares the host kernel. Only build projects you trust, keep the app bound to localhost, run one worker, and do not expose this unauthenticated MVP to other users or the public internet. Deployments upload the validated artifact to Cloudflare and create a public preview URL.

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

Open http://localhost:3000. The API health check is at http://127.0.0.1:8000/health and its interactive API documentation is at http://127.0.0.1:8000/docs.

Set `DEPLOYAI_DATA_DIR` in `.env` if you want to change the database, uploaded ZIPs, immutable per-build source snapshots, workspaces, and build artifacts location; use an absolute path and leave it blank to use `apps/api/data`. Both API and worker must use the same directory. ZIP uploads are limited to 20 MB; individual files to 25 MB; total extracted contents to 100 MB; and an archive to 2,000 entries. Each build container is limited to 1 CPU, 1 GiB RAM with no additional swap, 128 processes, and 15 minutes; the worker enforces a 2 GiB/50,000-entry workspace limit and a 100 MB artifact limit. Source snapshots, logs, and successful artifacts are retained in local storage, so disk usage accumulates until the data directory is manually cleaned.

## Configure Cloudflare Pages previews

1. Install the pinned Wrangler CLI globally before configuring credentials:

   ```powershell
   npm install --global wrangler@4.172.1
   ```

2. Create a Cloudflare API token restricted to the account and **Pages: Edit** permission. Find the account ID in the Cloudflare dashboard.
3. Edit the repository-root `.env` file and fill in the Cloudflare token and account ID values. Both the API and worker load this same file automatically when they start. The account ID is a 32-character hexadecimal value.

   The `.env` file is plain text on your computer. It is ignored by Git, but anyone with access to your computer can read it. Keep it private and do not paste its contents into chat or commit it. The credentials are not stored in DeployAI's database or sent to the browser; they are passed to the local Wrangler process.
4. Restart the API and worker after editing `.env`. The dashboard should report that Cloudflare Pages previews are ready.
5. After a successful build, enter the name of an **existing** Pages project and choose **Deploy preview**. DeployAI uses the `deployai-preview` branch, records the status and sanitized log locally, and displays the returned preview URL. It does not create Pages projects or deploy to the production branch.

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

When creating a project, enter a public repository URL such as `https://github.com/owner/repository`. Leave the branch blank to use the repository's default branch, or enter a branch name. GitHub imports are restricted to `github.com` repository URLs and public repositories; private-repository OAuth and webhooks are not included. The archive is limited to 20 MB and undergoes the same ZIP validation and analysis as an uploaded file. Importing does not start a build. DeployAI recognizes a single `.html` entry in a nested project folder; if it is not named `index.html`, it can be opened at its filename (for example `/Newyear.html`) but will not serve at the domain root.

## Try a build

1. In the dashboard, create a project from a ZIP or public GitHub repository containing a supported static HTML, React + Vite, or statically exported Next.js project.
2. Review and save the install command, build script, optional test script, and output directory.
3. Start Docker Desktop and the API, worker, and web app.
4. Choose **Build project**. Follow the queued/running stages and inspect logs or errors.
5. On success, download the build artifact ZIP or enter an existing Cloudflare Pages project name and deploy a preview.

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

1. Authentication, project ownership, and authorization.
2. Private-repository OAuth, GitHub webhooks, custom domains, and backend providers.

Do not enable public multi-user builds before adding authentication and stronger worker isolation, resource/egress controls, abuse limits, and a security review.
