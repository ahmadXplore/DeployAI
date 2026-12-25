"use client";

import { FormEvent, useState } from "react";

import { formatTimestamp } from "@/lib/api";
import type {
  AIProvider,
  AIStatus,
  AuditEvent,
  CloudflareStatus,
  ProviderConnection,
  WorkerStatus,
} from "@/types/deployai";

type SystemStatusViewProps = {
  apiConnected: boolean;
  workerStatus: WorkerStatus;
  cloudflareStatus: CloudflareStatus;
  providerConnections: ProviderConnection[];
  onConnectCloudflare: (
    accountId: string,
    apiToken: string,
    label: string,
  ) => Promise<void>;
  onRevokeConnection: (connectionId: string) => Promise<void>;
  onRunCleanup: () => Promise<void>;
  aiStatus: AIStatus;
  aiProvider: AIProvider;
  onChangeAIProvider: (provider: AIProvider) => void;
  managedAuthEnabled: boolean;
  auditEvents: AuditEvent[];
};

export function SystemStatusView({
  apiConnected,
  workerStatus,
  cloudflareStatus,
  providerConnections,
  onConnectCloudflare,
  onRevokeConnection,
  onRunCleanup,
  aiStatus,
  aiProvider,
  onChangeAIProvider,
  managedAuthEnabled,
  auditEvents,
}: SystemStatusViewProps) {
  const activeCf = providerConnections.find((item) => item.provider === "cloudflare") ?? null;
  const [accountId, setAccountId] = useState(activeCf?.account_id ?? "");
  const [apiToken, setApiToken] = useState("");
  const [label, setLabel] = useState(activeCf?.label ?? "Personal Cloudflare");
  const [showToken, setShowToken] = useState(false);
  const [savingCf, setSavingCf] = useState(false);
  const [cfError, setCfError] = useState("");
  const [confirmRevokeId, setConfirmRevokeId] = useState<string | null>(null);
  const [revokingId, setRevokingId] = useState<string | null>(null);
  const [cleaningStorage, setCleaningStorage] = useState(false);

  async function handleConnect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSavingCf(true);
    setCfError("");
    try {
      await onConnectCloudflare(accountId.trim(), apiToken.trim(), label.trim());
      setApiToken("");
      setShowToken(false);
    } catch (reason) {
      setCfError(
        reason instanceof Error ? reason.message : "Could not connect Cloudflare account.",
      );
    } finally {
      setSavingCf(false);
    }
  }

  async function handleRevoke(connectionId: string) {
    setRevokingId(connectionId);
    setCfError("");
    try {
      await onRevokeConnection(connectionId);
      setConfirmRevokeId(null);
    } catch (reason) {
      setCfError(
        reason instanceof Error ? reason.message : "Could not revoke Cloudflare connection.",
      );
    } finally {
      setRevokingId(null);
    }
  }
  return (
    <div className="animate-in">
      <div className="page-head">
        <div>
          <div className="eyebrow">Environment Diagnostics</div>
          <h1 className="page-title">System &amp; AI Configuration</h1>
          <p className="page-sub">
            Live control-plane health, container engine status, AI provider routing, and workspace audit log.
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
                {cloudflareStatus.configured
                  ? cloudflareStatus.source === "byo"
                    ? "Personal BYO Ready"
                    : "Configured"
                  : "Not configured"}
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

          <div style={{ marginTop: 12, display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
            <span className="hint" style={{ margin: 0 }}>
              Prune old source snapshots &amp; artifacts beyond latest 10 builds/project:
            </span>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              disabled={cleaningStorage}
              onClick={async () => {
                setCleaningStorage(true);
                try {
                  await onRunCleanup();
                } finally {
                  setCleaningStorage(false);
                }
              }}
            >
              {cleaningStorage ? "Cleaning…" : "Clean up old artifacts"}
            </button>
          </div>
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

      {/* BYO Cloudflare Provider Connection */}
      <div className="panel" style={{ marginTop: 16 }}>
        <div className="panel-head">
          <div>
            <h2 className="panel-title">Bring Your Own Cloudflare Account</h2>
            <p className="panel-sub">
              Use your own Cloudflare Account ID and Pages: Edit API token (encrypted with Fernet AES) instead of shared host credentials
            </p>
          </div>
          <span className={`badge ${activeCf ? "badge-ok" : "badge-muted"}`}>
            {activeCf ? "BYO Active" : "Using Host Default"}
          </span>
        </div>

        {cfError && (
          <div className="banner banner-error" role="alert">
            {cfError}
          </div>
        )}

        <div className="wb-grid">
          <form onSubmit={handleConnect}>
            <div className="field">
              <label className="field-label" htmlFor="cf-label">
                Connection label
              </label>
              <input
                id="cf-label"
                className="input"
                value={label}
                onChange={(e) => setLabel(e.target.value)}
                placeholder="Personal Cloudflare"
                maxLength={80}
                required
              />
            </div>

            <div className="field">
              <label className="field-label" htmlFor="cf-account-id">
                Cloudflare Account ID
                <span className="field-opt">32 HEX CHARS</span>
              </label>
              <input
                id="cf-account-id"
                className="input input-mono"
                value={accountId}
                onChange={(e) => setAccountId(e.target.value)}
                placeholder="32-character hexadecimal account ID"
                pattern="[a-fA-F0-9]{32}"
                maxLength={32}
                required
              />
            </div>

            <div className="field">
              <label className="field-label" htmlFor="cf-api-token">
                Cloudflare API Token (Pages: Edit)
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  style={{ height: 20, padding: "0 4px", fontSize: 11 }}
                  onClick={() => setShowToken((prev) => !prev)}
                >
                  {showToken ? "Hide" : "Show"}
                </button>
              </label>
              <input
                id="cf-api-token"
                className="input input-mono"
                type={showToken ? "text" : "password"}
                value={apiToken}
                onChange={(e) => setApiToken(e.target.value)}
                placeholder={activeCf ? "Enter new token to rotate" : "Paste Cloudflare API token"}
                minLength={10}
                maxLength={512}
                required
              />
            </div>

            <button
              type="submit"
              className="btn btn-signal"
              style={{ width: "100%" }}
              disabled={savingCf}
            >
              {savingCf
                ? "Verifying with Cloudflare…"
                : activeCf
                ? "Update & verify BYO connection →"
                : "Connect Cloudflare account →"}
            </button>
          </form>

          <div>
            {activeCf ? (
              <div
                style={{
                  border: "1px solid var(--border)",
                  borderRadius: "var(--radius-md)",
                  padding: 14,
                  background: "var(--bg-canvas)",
                }}
              >
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 8,
                    flexWrap: "wrap",
                  }}
                >
                  <strong style={{ fontSize: 14 }}>{activeCf.label}</strong>
                  <span className="badge badge-ok">Verified</span>
                </div>

                <div className="kv-list" style={{ marginTop: 10 }}>
                  <div className="kv-row">
                    <span>Account ID</span>
                    <code>{activeCf.account_id}</code>
                  </div>
                  <div className="kv-row">
                    <span>Stored Token</span>
                    <code>{activeCf.masked_token}</code>
                  </div>
                  <div className="kv-row">
                    <span>Updated</span>
                    <span className="tabular">{formatTimestamp(activeCf.updated_at)}</span>
                  </div>
                </div>

                <div style={{ marginTop: 12, display: "flex", gap: 8 }}>
                  {confirmRevokeId === activeCf.id ? (
                    <>
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        disabled={revokingId === activeCf.id}
                        onClick={() => void handleRevoke(activeCf.id)}
                      >
                        {revokingId === activeCf.id ? "Revoking…" : "Confirm revoke"}
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        disabled={revokingId === activeCf.id}
                        onClick={() => setConfirmRevokeId(null)}
                      >
                        Cancel
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      onClick={() => setConfirmRevokeId(activeCf.id)}
                    >
                      Revoke connection
                    </button>
                  )}
                </div>
              </div>
            ) : (
              <div className="empty-state" style={{ padding: "24px 16px" }}>
                <h3>No personal Cloudflare connection</h3>
                <p style={{ marginBottom: 0 }}>
                  Connect your own Cloudflare Account ID and scoped <strong>Pages: Edit</strong> token so your sites publish to your own quota and account.
                </p>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Audit Trail */}
      <div className="panel" style={{ marginTop: 16 }}>
        <div className="panel-head">
          <div>
            <h2 className="panel-title">Audit Trail</h2>
            <p className="panel-sub">Recorded rollbacks, domain changes, and project deletions</p>
          </div>
          <span className="badge badge-muted tabular">{auditEvents.length} events</span>
        </div>

        {auditEvents.length === 0 ? (
          <p className="hint" style={{ margin: 0 }}>
            No audit events recorded yet. Rollbacks, custom domain actions, and project deletions appear here.
          </p>
        ) : (
          <div className="table-wrap" style={{ boxShadow: "none" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Action</th>
                  <th>Project</th>
                  <th>Details</th>
                  <th>Time</th>
                </tr>
              </thead>
              <tbody>
                {auditEvents.map((evt) => (
                  <tr key={evt.id}>
                    <td>
                      <span className="badge badge-signal mono">{evt.action}</span>
                    </td>
                    <td className="mono tabular" style={{ fontSize: 12 }}>
                      {evt.project_id ? `#${evt.project_id.slice(0, 8)}` : "—"}
                    </td>
                    <td className="mono" style={{ fontSize: 11.5, color: "var(--ink-secondary)" }}>
                      {Object.entries(evt.metadata)
                        .map(([k, v]) => `${k}=${String(v)}`)
                        .join(" · ") || "—"}
                    </td>
                    <td className="tabular" style={{ color: "var(--ink-muted)" }}>
                      {formatTimestamp(evt.created_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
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
