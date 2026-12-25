# Supported Frameworks & Platform Limits

## Supported Frameworks (Static & Frontend Builds)

1. **Plain Static HTML (`static-html`)**
   - Copied directly in the worker without launching Docker.
   - Automatically maps a single root `.html` file (for example `Newyear.html`) to `index.html` in the build artifact when `index.html` is absent.

2. **React + Vite (`react-vite`)**
   - Detects `npm`, `pnpm`, or `yarn` from lockfiles (`package-lock.json`, `pnpm-lock.yaml`, `yarn.lock`).
   - Runs dependency install + optional test script + Vite build script inside Docker and validates the configured output folder (default `dist`).

3. **Next.js Static Export (`nextjs-static`)**
   - Supported when Next.js static export configuration (`output: "export"`) produces a static `out/` directory.
   - Server-rendered Next.js (`nextjs`), Node/Express backends, Python backends, and Docker Compose apps are rejected clearly with actionable warnings (`supported: false`).

## Current Platform Limits

- Upload ZIP size: `20 MB` max compressed (`100 MB` extracted, `25 MB` single file, `2,000` entries)
- GitHub imports: Public `https://github.com/owner/repository` URLs (`20 MB` archive cap)
- Build container limits: `1 CPU`, `1 GiB RAM` (`0` additional swap), `128 PIDs`, `2 GiB` / `50,000` files workspace cap, `15 minutes` timeout
- Environment variables: Up to `50` encrypted variables per project
- Retention policy: Retains the latest `10` builds per project plus active/deployed rollback artifacts; older build files can be pruned by the worker or from **System & AI → Clean up old artifacts**.
