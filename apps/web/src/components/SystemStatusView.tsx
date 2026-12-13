"use client";

import type {
  AIProvider,
  AIStatus,
  CloudflareStatus,
  WorkerStatus,
} from "@/types/deployai";

type SystemStatusViewProps = {
  apiConnected: boolean;
  workerStatus: WorkerStatus;
  cloudflareStatus: CloudflareStatus;
  aiStatus: AIStatus;
  aiProvider: AIProvider;
  onChangeAIProvider: (provider: AIProvider) => void;
  managedAuthEnabled: boolean;
};

export function SystemStatusView({
  apiConnected,
  workerStatus,
  cloudflareStatus,
  aiStatus,
  aiProvider,
  onChangeAIProvider,
  managedAuthEnabled,
}: SystemStatusViewProps) {
  return (
    <div className="animate-in">
      <div className="page-head">
        <div>
          <div className="eyebrow">Environment Diagnostics</div>
          <h1 className="page-title">System &amp; AI Configuration</h1>
          <p className="page-sub">
            Live control-plane health, container engine status, and AI assistant routing.
          </p>
        </div>
      </div>

      <div className="wb-grid">
        <div className="panel">
          <div className="panel-head">
            <div>
              <h2 className="panel-title">Runtime Services</h2>
              <p className="panel-sub">Observed from FastAPI /health endpoint</p>
            </div>
          </div>

          <div className="kv-list">
            <div className="kv-row">
              <span>FastAPI Control Plane</span>
              <span className={`badge ${apiConnected ? "badge-ok" : "badge-err"}`}>
                {apiConnected ? "Connected" : "Unavailable"}
              </span>
            </div>
            <div className="kv-row">
              <span>Build &amp; Deploy Worker</span>
              <span
                className={`badge ${
                  workerStatus.state === "ready"
                    ? "badge-ok"
                    : workerStatus.state === "docker_unavailable"
                    ? "badge-warn"
                    : "badge-err"
                }`}
              >
                {workerStatus.state}
              </span>
            </div>
            <div className="kv-row">
              <span>Cloudflare Pages + Wrangler</span>
              <span
                className={`badge ${
                  cloudflareStatus.configured ? "badge-ok" : "badge-warn"
                }`}
              >
                {cloudflareStatus.configured ? "Configured" : "Not configured"}
              </span>
            </div>
            <div className="kv-row">
              <span>Authentication Mode</span>
              <code>{managedAuthEnabled ? "Neon Managed Auth (EdDSA)" : "Local Development"}</code>
            </div>
            {managedAuthEnabled && (
              <div className="kv-row">
                <span>Idle Session Isolation</span>
                <code>20 min auto-logout + state wipe</code>
              </div>
            )}
          </div>

          <p className="hint" style={{ marginTop: 12 }}>
            Worker status detail: {workerStatus.message}
          </p>
        </div>

        <div className="panel">
          <div className="panel-head">
            <div>
              <h2 className="panel-title">AI Assistant Provider</h2>
              <p className="panel-sub">Choose local privacy or hosted inference</p>
            </div>
          </div>

          <div className="seg-tabs" style={{ width: "100%", display: "grid", gridTemplateColumns: "1fr 1fr", marginBottom: 14 }}>
            <button
              type="button"
              className={`seg-tab ${aiProvider === "ollama" ? "active" : ""}`}
              onClick={() => onChangeAIProvider("ollama")}
            >
              Ollama (Local)
            </button>
            <button
              type="button"
              className={`seg-tab ${aiProvider === "groq" ? "active" : ""}`}
              disabled={!aiStatus.groq.configured}
              onClick={() => onChangeAIProvider("groq")}
            >
              Groq (Cloud)
            </button>
          </div>

          <div className="kv-list">
            <div className="kv-row">
              <span>Ollama model (127.0.0.1:11434)</span>
              <code>{aiStatus.ollama.model}</code>
            </div>
            <div className="kv-row">
              <span>Groq status</span>
              <span className={`badge ${aiStatus.groq.configured ? "badge-ok" : "badge-muted"}`}>
                {aiStatus.groq.configured ? "API key loaded" : "No API key"}
              </span>
            </div>
            <div className="kv-row">
              <span>Groq model</span>
              <code>{aiStatus.groq.model}</code>
            </div>
          </div>

          <div className="banner banner-info" style={{ marginTop: 14, marginBottom: 0 }}>
            <span style={{ fontSize: 12.5 }}>
              {aiProvider === "groq"
                ? "Groq receives framework metadata and classified error signals only—never uploaded source code or raw build logs."
                : "Ollama runs on localhost and receives sanitized build log excerpts without leaving your machine."}
            </span>
          </div>
        </div>
      </div>

      <div className="safety-footer">
        <span className="dot warn" style={{ marginTop: 6 }} />
        <div>
          <strong>Build isolation &amp; trust model:</strong> Node.js builds execute inside disposable{" "}
          <code>node:22-bookworm-slim</code> containers (1 CPU, 1 GiB RAM, 128 PIDs, read-only root, dropped Linux capabilities, non-root{" "}
          <code>node</code> user). Credentials for Cloudflare and Groq remain in the API/worker environment and are never passed to the browser or build container.
        </div>
      </div>
    </div>
  );
}
