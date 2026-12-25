"use client";

import { ChangeEvent, FormEvent, useEffect, useId, useState } from "react";

import { API_URL, formatFramework, formatRelativeDate, formatTimestamp } from "@/lib/api";
import type {
  AIProvider,
  AIStatus,
  BuildConfig,
  BuildConfigSuggestion,
  CloudflareStatus,
  DeploymentEnvironment,
  DomainRecord,
  EnvVarRecord,
  EnvVarScope,
  Project,
  WebhookActivationResult,
  WorkbenchTab,
} from "@/types/deployai";
import { MarkdownRenderer } from "./MarkdownRenderer";
import { PipelineStepper } from "./PipelineStepper";

type ProjectWorkbenchProps = {
  project: Project;
  cloudflareStatus: CloudflareStatus;
  aiProvider: AIProvider;
  aiStatus: AIStatus;
  aiBusyKey: string | null;
  aiResults: Record<string, string>;
  aiErrors: Record<string, string>;
  aiSuggestions: Record<string, BuildConfigSuggestion>;
  buildingProject: string | null;
  deployingBuild: string | null;
  rollingBackId: string | null;
  downloadingBuild: string | null;
  onBack: () => void;
  onUploadSource: (projectId: string, file: File) => Promise<void>;
  onSaveConfig: (projectId: string, config: BuildConfig) => Promise<void>;
  onStartBuild: (projectId: string) => Promise<void>;
  onCancelBuild: (buildId: string) => Promise<void>;
  onDownloadArtifact: (buildId: string, artifactUrl: string) => Promise<void>;
  onStartDeployment: (
    buildId: string,
    projectName: string,
    environment: DeploymentEnvironment,
  ) => Promise<void>;
  onRollbackDeployment: (deploymentId: string) => Promise<void>;
  onDeleteSite: (projectId: string, pagesProjectName: string) => Promise<void>;
  onAddDomain: (
    projectId: string,
    pagesProjectName: string,
    hostname: string,
  ) => Promise<void>;
  onVerifyDomain: (projectId: string, domainId: string) => Promise<void>;
  onDeleteDomain: (projectId: string, domainId: string) => Promise<void>;
  onSaveEnvVar: (
    projectId: string,
    key: string,
    value: string,
    environment: EnvVarScope,
  ) => Promise<void>;
  onDeleteEnvVar: (projectId: string, envId: string) => Promise<void>;
  onEnableWebhook: (projectId: string) => Promise<WebhookActivationResult>;
  onDisableWebhook: (projectId: string) => Promise<void>;
  onDeleteProject: (projectId: string) => Promise<void>;
  onRequestSummary: (projectId: string) => void;
  onRequestDiagnosis: (buildId: string) => void;
  onRequestConfigSuggestion: (buildId: string) => void;
  onApplySuggestedConfig: (projectId: string, config: BuildConfig) => Promise<void>;
};

export function ProjectWorkbench({
  project,
  cloudflareStatus,
  aiProvider,
  aiStatus,
  aiBusyKey,
  aiResults,
  aiErrors,
  aiSuggestions,
  buildingProject,
  deployingBuild,
  rollingBackId,
  downloadingBuild,
  onBack,
  onUploadSource,
  onSaveConfig,
  onStartBuild,
  onCancelBuild,
  onDownloadArtifact,
  onStartDeployment,
  onRollbackDeployment,
  onDeleteSite,
  onAddDomain,
  onVerifyDomain,
  onDeleteDomain,
  onSaveEnvVar,
  onDeleteEnvVar,
  onEnableWebhook,
  onDisableWebhook,
  onDeleteProject,
  onRequestSummary,
  onRequestDiagnosis,
  onRequestConfigSuggestion,
  onApplySuggestedConfig,
}: ProjectWorkbenchProps) {
  const [tab, setTab] = useState<WorkbenchTab>("overview");
  const [uploadingSource, setUploadingSource] = useState(false);
  const [sourceError, setSourceError] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deletingProject, setDeletingProject] = useState(false);
  const [deleteError, setDeleteError] = useState("");
  const [confirmSiteDelete, setConfirmSiteDelete] = useState<string | null>(null);
  const [deletingSite, setDeletingSite] = useState<string | null>(null);
  const [siteDeleteError, setSiteDeleteError] = useState("");
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [webhookBusy, setWebhookBusy] = useState(false);
  const [webhookError, setWebhookError] = useState("");
  const [webhookSecretInfo, setWebhookSecretInfo] = useState<WebhookActivationResult | null>(
    null,
  );
  const [confirmDisableWebhook, setConfirmDisableWebhook] = useState(false);

  const latestSucceededBuild = project.builds.find(
    (b) => b.status === "succeeded" && b.artifact_available,
  );
  const allDeployments = project.builds.flatMap((build) =>
    build.deployments.map((d) => ({
      ...d,
      buildId: build.id,
      artifactAvailable: build.artifact_available,
    })),
  );
  const domains: DomainRecord[] = project.domains ?? [];
  const envVars: EnvVarRecord[] = project.env_vars ?? [];
  const liveBuild = project.builds.find((b) =>
    ["queued", "running"].includes(b.status),
  );
  const hasActiveDeployment = allDeployments.some((d) =>
    ["queued", "running"].includes(d.status),
  );
  const liveSites = Array.from(
    new Set(
      allDeployments
        .filter((d) => d.status === "succeeded" && d.deployment_url)
        .map((d) => d.project_name),
    ),
  );
  const defaultPagesSiteName = liveSites[0] ?? allDeployments[0]?.project_name ?? "";

  async function handleConfirmDeleteSite(siteName: string) {
    setDeletingSite(siteName);
    setSiteDeleteError("");
    try {
      await onDeleteSite(project.id, siteName);
      setConfirmSiteDelete(null);
    } catch (reason) {
      setSiteDeleteError(
        reason instanceof Error ? reason.message : "Could not delete the Cloudflare site.",
      );
    } finally {
      setDeletingSite(null);
    }
  }

  async function copyText(key: string, value: string) {
    await navigator.clipboard.writeText(value).catch(() => null);
    setCopiedKey(key);
    window.setTimeout(() => setCopiedKey(null), 1400);
  }

  async function handleZipUpload(event: ChangeEvent<HTMLInputElement>) {
    const selected = event.target.files?.[0];
    if (!selected) return;
    setUploadingSource(true);
    setSourceError("");
    try {
      await onUploadSource(project.id, selected);
    } catch (reason) {
      setSourceError(
        reason instanceof Error ? reason.message : "Could not upload ZIP archive.",
      );
    } finally {
      setUploadingSource(false);
      event.target.value = "";
    }
  }

  async function handleBuildClick() {
    await onStartBuild(project.id);
    setTab("pipeline");
  }

  async function handleConfirmDelete() {
    setDeletingProject(true);
    setDeleteError("");
    try {
      await onDeleteProject(project.id);
    } catch (reason) {
      setDeleteError(
        reason instanceof Error ? reason.message : "Could not delete project.",
      );
      setDeletingProject(false);
    }
  }

  async function handleEnableWebhook() {
    setWebhookBusy(true);
    setWebhookError("");
    try {
      const result = await onEnableWebhook(project.id);
      setWebhookSecretInfo(result);
      setConfirmDisableWebhook(false);
    } catch (reason) {
      setWebhookError(
        reason instanceof Error ? reason.message : "Could not configure GitHub webhook.",
      );
    } finally {
      setWebhookBusy(false);
    }
  }

  async function handleDisableWebhook() {
    setWebhookBusy(true);
    setWebhookError("");
    try {
      await onDisableWebhook(project.id);
      setWebhookSecretInfo(null);
      setConfirmDisableWebhook(false);
    } catch (reason) {
      setWebhookError(
        reason instanceof Error ? reason.message : "Could not disable GitHub webhook.",
      );
    } finally {
      setWebhookBusy(false);
    }
  }

  return (
    <div className="animate-in">
      {/* Workbench Header */}
      <section className="workbench-header">
        <div className="workbench-top">
          <div className="workbench-id">
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={onBack}
              aria-label="Back to projects"
            >
              ← Back
            </button>
            <div className="p-avatar" style={{ width: 42, height: 42, fontSize: 17 }}>
              {project.name.charAt(0).toUpperCase()}
            </div>
            <div>
              <div style={{ display: "flex", alignItems: "center", gap: 9, flexWrap: "wrap" }}>
                <h1 className="page-title" style={{ fontSize: 21 }}>
                  {project.name}
                </h1>
                {project.analysis ? (
                  <span
                    className={`badge ${
                      project.analysis.supported ? "badge-signal" : "badge-warn"
                    }`}
                  >
                    {formatFramework(project.analysis.framework)}
                  </span>
                ) : (
                  <span className="badge badge-muted">No source uploaded</span>
                )}
                {liveBuild && (
                  <span className="badge badge-warn">
                    {liveBuild.status}
                    {liveBuild.current_stage
                      ? ` · ${liveBuild.current_stage.replaceAll("_", " ")}`
                      : ""}
                  </span>
                )}
              </div>
              <div className="p-meta" style={{ marginTop: 4 }}>
                <span className="mono">#{project.id.slice(0, 8)}</span> ·{" "}
                {project.source_filename ?? "No ZIP attached"} · Created{" "}
                {formatRelativeDate(project.created_at)}
                {project.repository_url && (
                  <>
                    {" "}
                    ·{" "}
                    <span className="mono">
                      {project.default_branch ?? "main"}
                      {project.last_commit_sha
                        ? ` @ ${project.last_commit_sha.slice(0, 7)}`
                        : ""}
                    </span>
                  </>
                )}
              </div>
            </div>
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <label
              className="btn btn-secondary btn-sm"
              style={{ cursor: uploadingSource ? "wait" : "pointer" }}
            >
              <input
                type="file"
                accept=".zip,application/zip"
                onChange={handleZipUpload}
                disabled={uploadingSource}
                style={{ display: "none" }}
              />
              {uploadingSource
                ? "Uploading…"
                : project.source_filename
                ? "Replace ZIP"
                : "Upload ZIP"}
            </label>

            {project.analysis?.supported && project.build_config && (
              <button
                type="button"
                className="btn btn-signal btn-sm"
                disabled={buildingProject === project.id || Boolean(liveBuild)}
                onClick={() => void handleBuildClick()}
              >
                {buildingProject === project.id
                  ? "Queuing…"
                  : liveBuild
                  ? "Build active…"
                  : "Run build →"}
              </button>
            )}
          </div>
        </div>

        {sourceError && (
          <div className="banner banner-error" style={{ marginBottom: 14 }}>
            {sourceError}
          </div>
        )}

        <div className="workbench-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={tab === "overview"}
            className={`wb-tab ${tab === "overview" ? "active" : ""}`}
            onClick={() => setTab("overview")}
          >
            Overview &amp; Build Plan
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "pipeline"}
            className={`wb-tab ${tab === "pipeline" ? "active" : ""}`}
            onClick={() => setTab("pipeline")}
          >
            Pipeline &amp; Logs
            <span className="badge badge-muted tabular" style={{ padding: "1px 7px" }}>
              {project.builds.length}
            </span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "deployments"}
            className={`wb-tab ${tab === "deployments" ? "active" : ""}`}
            onClick={() => setTab("deployments")}
          >
            Cloudflare Deployments
            <span className="badge badge-muted tabular" style={{ padding: "1px 7px" }}>
              {allDeployments.length}
            </span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "domains"}
            className={`wb-tab ${tab === "domains" ? "active" : ""}`}
            onClick={() => setTab("domains")}
          >
            Custom Domains
            <span className="badge badge-muted tabular" style={{ padding: "1px 7px" }}>
              {domains.length}
            </span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "env"}
            className={`wb-tab ${tab === "env" ? "active" : ""}`}
            onClick={() => setTab("env")}
          >
            Environment Variables
            <span className="badge badge-muted tabular" style={{ padding: "1px 7px" }}>
              {envVars.length}
            </span>
          </button>
        </div>
      </section>

      {/* TAB 1: OVERVIEW & PLAN */}
      {tab === "overview" && (
        <div className="wb-grid animate-in">
          {/* Left Column: Analysis + AI Summary */}
          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <div className="panel">
              <div className="panel-head">
                <div>
                  <h2 className="panel-title">Static Source Analysis</h2>
                  <p className="panel-sub">Detected automatically from your uploaded archive</p>
                </div>
                {project.analysis && (
                  <span className="badge badge-signal tabular">
                    {Math.round(project.analysis.confidence * 100)}% match
                  </span>
                )}
              </div>

              {project.analysis ? (
                <>
                  <div className="confidence-bar">
                    <div
                      className="confidence-fill"
                      style={{ width: `${Math.round(project.analysis.confidence * 100)}%` }}
                    />
                  </div>
                  <div className="kv-list">
                    <div className="kv-row">
                      <span>Framework</span>
                      <strong>{formatFramework(project.analysis.framework)}</strong>
                    </div>
                    <div className="kv-row">
                      <span>Package manager</span>
                      <code>{project.analysis.package_manager ?? "None (Static)"}</code>
                    </div>
                    <div className="kv-row">
                      <span>Detected install</span>
                      <code>{project.analysis.install_command ?? "No install needed"}</code>
                    </div>
                    <div className="kv-row">
                      <span>Detected build</span>
                      <code>{project.analysis.build_command ?? "Direct static copy"}</code>
                    </div>
                    <div className="kv-row">
                      <span>Output directory</span>
                      <code>{project.analysis.output_directory}</code>
                    </div>
                    {project.analysis.source_directory && (
                      <div className="kv-row">
                        <span>Unwrapped root folder</span>
                        <code>{project.analysis.source_directory}</code>
                      </div>
                    )}
                  </div>

                  {project.analysis.warnings.length > 0 && (
                    <div className="banner banner-info" style={{ marginTop: 14, marginBottom: 0 }}>
                      <span style={{ fontSize: 12.5 }}>{project.analysis.warnings[0]}</span>
                    </div>
                  )}
                </>
              ) : (
                <div className="empty-state" style={{ padding: "28px 16px" }}>
                  <p style={{ marginBottom: 0 }}>
                    Upload a <code>.zip</code> archive using the <strong>Upload ZIP</strong> button above to analyze its stack and unlock builds.
                  </p>
                </div>
              )}
            </div>

            {project.analysis && (
              <div className="panel">
                <div className="panel-head" style={{ marginBottom: 6 }}>
                  <div>
                    <h2 className="panel-title">AI Project Summary</h2>
                    <p className="panel-sub">
                      Advisory summary from detected metadata ({aiProvider === "ollama" ? "Local Ollama" : "Hosted Groq"})
                    </p>
                  </div>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    disabled={aiBusyKey !== null || !aiStatus[aiProvider].configured}
                    onClick={() => onRequestSummary(project.id)}
                  >
                    {aiBusyKey === `project-${project.id}` ? "Thinking…" : "Summarize"}
                  </button>
                </div>

                {aiErrors[`project-${project.id}`] && (
                  <div className="banner banner-error" style={{ marginTop: 10, marginBottom: 0 }}>
                    {aiErrors[`project-${project.id}`]}
                  </div>
                )}

                {aiResults[`project-${project.id}`] ? (
                  <div className="ai-box">
                    <MarkdownRenderer content={aiResults[`project-${project.id}`]} />
                  </div>
                ) : (
                  <p className="hint" style={{ marginTop: 8 }}>
                    AI never executes commands or edits source files. Click <strong>Summarize</strong> to generate next-step checks.
                  </p>
                )}
              </div>
            )}
          </div>

          {/* Right Column: Build Config Editor + Danger Zone */}
          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <div className="panel">
              <div className="panel-head">
                <div>
                  <h2 className="panel-title">Build Plan Configuration</h2>
                  <p className="panel-sub">Allowlisted commands and verified output path</p>
                </div>
              </div>

              {project.analysis?.supported && project.build_config ? (
                <BuildPlanEditor
                  key={`${project.id}-${project.build_config.updated_at ?? ""}`}
                  project={project}
                  building={buildingProject === project.id || Boolean(liveBuild)}
                  onSave={(cfg) => onSaveConfig(project.id, cfg)}
                  onBuild={() => void handleBuildClick()}
                />
              ) : (
                <div className="empty-state" style={{ padding: "28px 16px" }}>
                  <p style={{ marginBottom: 0 }}>
                    {project.analysis
                      ? "This project type is not supported by the isolated build worker yet."
                      : "Upload a supported Static HTML, React + Vite, or Next.js static export archive to configure its build."}
                  </p>
                </div>
              )}
            </div>

            {project.repository_url && (
              <div className="panel">
                <div className="panel-head" style={{ marginBottom: 10 }}>
                  <div>
                    <h2 className="panel-title">GitHub Webhook Auto-Deploy</h2>
                    <p className="panel-sub">
                      Signed HMAC-SHA256 push trigger for{" "}
                      <code className="mono">{project.default_branch ?? "main"}</code>
                    </p>
                  </div>
                  <span
                    className={`badge ${
                      project.webhook_enabled ? "badge-ok" : "badge-muted"
                    }`}
                  >
                    {project.webhook_enabled ? "Webhook Active" : "Disabled"}
                  </span>
                </div>

                {webhookError && (
                  <div className="banner banner-error" role="alert">
                    {webhookError}
                  </div>
                )}

                <div className="kv-list" style={{ marginBottom: 12 }}>
                  <div className="kv-row">
                    <span>Repository</span>
                    <code>{project.repository_url}</code>
                  </div>
                  <div className="kv-row">
                    <span>Tracked commit</span>
                    <code>
                      {project.last_commit_sha ? project.last_commit_sha.slice(0, 12) : "—"}
                    </code>
                  </div>
                  <div className="kv-row">
                    <span>Payload URL</span>
                    <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      <code>{`${API_URL}/api/v1/webhooks/github/${project.id}`}</code>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        style={{ height: 24, padding: "0 6px", fontSize: 11 }}
                        onClick={() =>
                          void copyText(
                            "webhook-url",
                            `${API_URL}/api/v1/webhooks/github/${project.id}`,
                          )
                        }
                      >
                        {copiedKey === "webhook-url" ? "Copied" : "Copy"}
                      </button>
                    </div>
                  </div>
                </div>

                {webhookSecretInfo && webhookSecretInfo.project_id === project.id && (
                  <div className="banner banner-success" style={{ flexDirection: "column", alignItems: "stretch", gap: 6 }}>
                    <strong style={{ fontSize: 12 }}>
                      Copy your webhook secret now (shown once):
                    </strong>
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                      <code className="mono" style={{ fontSize: 11.5, wordBreak: "break-all" }}>
                        {webhookSecretInfo.secret}
                      </code>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => void copyText("webhook-secret", webhookSecretInfo.secret)}
                      >
                        {copiedKey === "webhook-secret" ? "Copied" : "Copy secret"}
                      </button>
                    </div>
                  </div>
                )}

                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="btn btn-signal btn-sm"
                    disabled={webhookBusy}
                    onClick={() => void handleEnableWebhook()}
                  >
                    {webhookBusy
                      ? "Configuring…"
                      : project.webhook_enabled
                      ? "Rotate webhook secret"
                      : "Enable webhook"}
                  </button>

                  {project.webhook_enabled &&
                    (confirmDisableWebhook ? (
                      <>
                        <button
                          type="button"
                          className="btn btn-danger btn-sm"
                          disabled={webhookBusy}
                          onClick={() => void handleDisableWebhook()}
                        >
                          Confirm disable
                        </button>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          disabled={webhookBusy}
                          onClick={() => setConfirmDisableWebhook(false)}
                        >
                          Cancel
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        disabled={webhookBusy}
                        onClick={() => setConfirmDisableWebhook(true)}
                      >
                        Disable webhook
                      </button>
                    ))}
                </div>
              </div>
            )}

            <div className="panel" style={{ borderColor: "var(--crimson-border)" }}>
              <div className="panel-head" style={{ marginBottom: 8 }}>
                <div>
                  <h2 className="panel-title" style={{ color: "var(--crimson)" }}>
                    Delete Project
                  </h2>
                  <p className="panel-sub">
                    Permanently removes this project, build logs, source snapshots, and local artifacts.
                  </p>
                </div>
              </div>

              {deleteError && (
                <div className="banner banner-error" style={{ marginBottom: 10 }}>
                  {deleteError}
                </div>
              )}

              {!confirmDelete ? (
                <button
                  type="button"
                  className="btn btn-danger btn-sm"
                  disabled={Boolean(liveBuild) || hasActiveDeployment}
                  onClick={() => setConfirmDelete(true)}
                >
                  Delete project
                </button>
              ) : (
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    disabled={deletingProject}
                    onClick={() => void handleConfirmDelete()}
                  >
                    {deletingProject ? "Deleting…" : "Confirm permanent delete"}
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    disabled={deletingProject}
                    onClick={() => setConfirmDelete(false)}
                  >
                    Cancel
                  </button>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* TAB 2: PIPELINE & LOGS */}
      {tab === "pipeline" && (
        <PipelineStepper
          builds={project.builds}
          aiProvider={aiProvider}
          aiStatus={aiStatus}
          aiBusyKey={aiBusyKey}
          aiResults={aiResults}
          aiErrors={aiErrors}
          aiSuggestions={aiSuggestions}
          downloadingBuild={downloadingBuild}
          onCancelBuild={(id) => void onCancelBuild(id)}
          onDownloadArtifact={(id, url) => void onDownloadArtifact(id, url)}
          onRequestDiagnosis={onRequestDiagnosis}
          onRequestConfigSuggestion={onRequestConfigSuggestion}
          onApplySuggestedConfig={onApplySuggestedConfig}
        />
      )}

      {/* TAB 3: CLOUDFLARE DEPLOYMENTS */}
      {tab === "deployments" && (
        <div className="wb-grid animate-in">
          <div className="panel">
            <div className="panel-head">
              <div>
                <h2 className="panel-title">Deploy to Cloudflare Pages</h2>
                <p className="panel-sub">Publish your latest verified build artifact globally</p>
              </div>
              <span
                className={`badge ${
                  cloudflareStatus.configured ? "badge-ok" : "badge-warn"
                }`}
              >
                {cloudflareStatus.configured ? "Wrangler ready" : "Not configured"}
              </span>
            </div>

            {!cloudflareStatus.configured ? (
              <div className="banner banner-info" style={{ marginBottom: 0 }}>
                {cloudflareStatus.message}
              </div>
            ) : !latestSucceededBuild ? (
              <div className="empty-state" style={{ padding: "28px 16px" }}>
                <h3>No deployable artifact yet</h3>
                <p>
                  Run a successful build first. Once an artifact ZIP is generated, you can deploy it to Production or Preview here.
                </p>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => setTab("pipeline")}
                >
                  Go to Pipeline &amp; Logs
                </button>
              </div>
            ) : (
              <CloudflareDeployPanel
                buildId={latestSucceededBuild.id}
                defaultSiteName={defaultPagesSiteName}
                busy={deployingBuild === latestSucceededBuild.id}
                disabled={hasActiveDeployment}
                onDeploy={(siteName, env) =>
                  void onStartDeployment(latestSucceededBuild.id, siteName, env)
                }
              />
            )}
          </div>

          <div className="panel">
            <div className="panel-head">
              <div>
                <h2 className="panel-title">Deployment History &amp; Rollback</h2>
                <p className="panel-sub">Verified URLs, health checks, rollback, and site takedown</p>
              </div>
            </div>

            {siteDeleteError && (
              <div className="banner banner-error" style={{ marginBottom: 12 }}>
                {siteDeleteError}
              </div>
            )}

            {liveSites.length > 0 && cloudflareStatus.configured && (
              <div
                style={{
                  border: "1px solid var(--crimson-border)",
                  background: "var(--crimson-soft)",
                  borderRadius: "var(--radius-md)",
                  padding: "11px 13px",
                  marginBottom: 14,
                  display: "flex",
                  flexDirection: "column",
                  gap: 8,
                }}
              >
                <div style={{ fontSize: 12, fontWeight: 700, color: "#991b1b" }}>
                  Published Cloudflare Pages Sites
                </div>
                {liveSites.map((siteName) => (
                  <div
                    key={siteName}
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: 8,
                      flexWrap: "wrap",
                    }}
                  >
                    <code className="mono" style={{ fontSize: 12, color: "var(--ink)" }}>
                      https://{siteName}.pages.dev
                    </code>
                    {confirmSiteDelete === siteName ? (
                      <div style={{ display: "flex", gap: 6 }}>
                        <button
                          type="button"
                          className="btn btn-danger btn-sm"
                          disabled={deletingSite === siteName || hasActiveDeployment}
                          onClick={() => void handleConfirmDeleteSite(siteName)}
                        >
                          {deletingSite === siteName ? "Deleting…" : "Confirm delete site"}
                        </button>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          disabled={deletingSite === siteName}
                          onClick={() => setConfirmSiteDelete(null)}
                        >
                          Cancel
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        disabled={hasActiveDeployment}
                        onClick={() => setConfirmSiteDelete(siteName)}
                      >
                        Delete live site
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}

            {allDeployments.length === 0 ? (
              <p className="hint">No Cloudflare Pages deployments triggered for this project yet.</p>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                {allDeployments.map((deployment, index) => (
                  <div
                    key={deployment.id}
                    style={{
                      border: "1px solid var(--border)",
                      borderRadius: "var(--radius-md)",
                      padding: 12,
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
                      <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                        <span
                          className={`badge ${
                            deployment.status === "succeeded"
                              ? "badge-ok"
                              : deployment.status === "failed"
                              ? "badge-err"
                              : deployment.status === "removed"
                              ? "badge-muted"
                              : "badge-warn"
                          }`}
                        >
                          {deployment.status}
                        </span>
                        <strong style={{ fontSize: 13 }}>{deployment.project_name}</strong>
                        <span className="badge badge-muted mono">{deployment.branch}</span>
                        {deployment.verification_status === "verified" && (
                          <span className="badge badge-signal tabular">
                            Verified · HTTP {deployment.http_status ?? 200}
                          </span>
                        )}
                        {deployment.verification_status === "failed" && (
                          <span className="badge badge-warn">Health check failed</span>
                        )}
                        {deployment.rollback_from_deployment_id && (
                          <span className="badge badge-muted">Rollback</span>
                        )}
                      </div>

                      <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                        {deployment.deployment_url && (
                          <>
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm"
                              onClick={() => void copyText(`url-${deployment.id}`, deployment.deployment_url!)}
                            >
                              {copiedKey === `url-${deployment.id}` ? "Copied" : "Copy URL"}
                            </button>
                            <a
                              href={deployment.deployment_url}
                              target="_blank"
                              rel="noreferrer"
                              className="btn btn-secondary btn-sm"
                              style={{ textDecoration: "none" }}
                            >
                              {deployment.branch === "production" ? "Open live site ↗" : "Open preview ↗"}
                            </a>
                          </>
                        )}

                        {index > 0 &&
                          deployment.status === "succeeded" &&
                          deployment.artifactAvailable &&
                          cloudflareStatus.configured && (
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              disabled={hasActiveDeployment || rollingBackId === deployment.id}
                              onClick={() => void onRollbackDeployment(deployment.id)}
                            >
                              {rollingBackId === deployment.id ? "Rolling back…" : "Rollback"}
                            </button>
                          )}
                      </div>
                    </div>

                    <div className="hint mono" style={{ marginTop: 6 }}>
                      Build #{deployment.buildId.slice(0, 8)} ·{" "}
                      {formatTimestamp(deployment.finished_at ?? deployment.created_at)}
                    </div>

                    {deployment.error && (
                      <div className="banner banner-error" style={{ marginTop: 10, marginBottom: 0 }}>
                        {deployment.error}
                      </div>
                    )}

                    {deployment.log && (
                      <details style={{ marginTop: 10 }}>
                        <summary
                          style={{
                            cursor: "pointer",
                            fontSize: 12,
                            color: "var(--ink-secondary)",
                            fontWeight: 600,
                          }}
                        >
                          View Wrangler output
                        </summary>
                        <pre
                          className="terminal-body"
                          style={{
                            marginTop: 8,
                            background: "var(--obsidian)",
                            borderRadius: 6,
                            maxHeight: 200,
                          }}
                        >
                          {deployment.log}
                        </pre>
                      </details>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 4: CUSTOM DOMAINS */}
      {tab === "domains" && (
        <CustomDomainsTab
          projectId={project.id}
          domains={domains}
          defaultPagesSiteName={defaultPagesSiteName}
          cloudflareConfigured={cloudflareStatus.configured}
          copiedKey={copiedKey}
          onCopy={copyText}
          onAddDomain={onAddDomain}
          onVerifyDomain={onVerifyDomain}
          onDeleteDomain={onDeleteDomain}
        />
      )}

      {/* TAB 5: ENCRYPTED ENVIRONMENT VARIABLES */}
      {tab === "env" && (
        <EnvVarsTab
          projectId={project.id}
          envVars={envVars}
          onSaveEnvVar={onSaveEnvVar}
          onDeleteEnvVar={onDeleteEnvVar}
        />
      )}
    </div>
  );
}

function CustomDomainsTab({
  projectId,
  domains,
  defaultPagesSiteName,
  cloudflareConfigured,
  copiedKey,
  onCopy,
  onAddDomain,
  onVerifyDomain,
  onDeleteDomain,
}: {
  projectId: string;
  domains: DomainRecord[];
  defaultPagesSiteName: string;
  cloudflareConfigured: boolean;
  copiedKey: string | null;
  onCopy: (key: string, value: string) => Promise<void>;
  onAddDomain: (
    projectId: string,
    pagesProjectName: string,
    hostname: string,
  ) => Promise<void>;
  onVerifyDomain: (projectId: string, domainId: string) => Promise<void>;
  onDeleteDomain: (projectId: string, domainId: string) => Promise<void>;
}) {
  const [pagesProjectName, setPagesProjectName] = useState(defaultPagesSiteName);
  const [hostname, setHostname] = useState("");
  const [busy, setBusy] = useState(false);
  const [verifyingId, setVerifyingId] = useState<string | null>(null);
  const [confirmRemoveId, setConfirmRemoveId] = useState<string | null>(null);
  const [removingId, setRemovingId] = useState<string | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!pagesProjectName && defaultPagesSiteName) {
      setPagesProjectName(defaultPagesSiteName);
    }
  }, [defaultPagesSiteName, pagesProjectName]);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await onAddDomain(projectId, pagesProjectName.trim(), hostname.trim());
      setHostname("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not add custom domain.");
    } finally {
      setBusy(false);
    }
  }

  async function handleVerify(domainId: string) {
    setVerifyingId(domainId);
    setError("");
    try {
      await onVerifyDomain(projectId, domainId);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not verify domain.");
    } finally {
      setVerifyingId(null);
    }
  }

  async function handleRemove(domainId: string) {
    setRemovingId(domainId);
    setError("");
    try {
      await onDeleteDomain(projectId, domainId);
      setConfirmRemoveId(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not remove domain.");
    } finally {
      setRemovingId(null);
    }
  }

  return (
    <div className="wb-grid animate-in">
      <div className="panel">
        <div className="panel-head">
          <div>
            <h2 className="panel-title">Attach Custom Domain</h2>
            <p className="panel-sub">Register a domain on Cloudflare Pages and receive manual DNS records</p>
          </div>
        </div>

        {error && (
          <div className="banner banner-error" role="alert">
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit}>
          <div className="field">
            <label className="field-label" htmlFor="domain-pages-project">
              Cloudflare Pages site name
            </label>
            <input
              id="domain-pages-project"
              className="input input-mono"
              value={pagesProjectName}
              onChange={(e) => setPagesProjectName(e.target.value)}
              placeholder="e.g. my-portfolio-site"
              pattern="[a-z0-9]([a-z0-9-]{0,56}[a-z0-9])?"
              maxLength={58}
              required
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="domain-hostname">
              Custom hostname
              <span className="field-opt">NO HTTP:// OR PATH</span>
            </label>
            <input
              id="domain-hostname"
              className="input input-mono"
              value={hostname}
              onChange={(e) => setHostname(e.target.value)}
              placeholder="app.example.com"
              maxLength={253}
              required
            />
          </div>

          <div className="banner banner-info" style={{ marginBottom: 16 }}>
            <span style={{ fontSize: 12 }}>
              Domain registration is purchased separately. DeployAI never asks for your registrar password—add the generated CNAME/TXT records at your DNS provider, then click Verify.
            </span>
          </div>

          <button
            type="submit"
            className="btn btn-signal"
            style={{ width: "100%" }}
            disabled={busy || !cloudflareConfigured}
          >
            {busy ? "Registering with Cloudflare…" : "Add custom domain →"}
          </button>
        </form>
      </div>

      <div className="panel">
        <div className="panel-head">
          <div>
            <h2 className="panel-title">DNS &amp; SSL Verification</h2>
            <p className="panel-sub">Configure these records at your DNS provider</p>
          </div>
        </div>

        {domains.length === 0 ? (
          <p className="hint">No custom domains attached to this project yet.</p>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            {domains.map((domain) => (
              <div
                key={domain.id}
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
                  <div style={{ display: "flex", alignItems: "center", gap: 7, flexWrap: "wrap" }}>
                    <strong className="mono" style={{ fontSize: 13.5 }}>
                      {domain.hostname}
                    </strong>
                    <span
                      className={`badge ${
                        domain.verification_status === "active"
                          ? "badge-ok"
                          : domain.verification_status === "failed"
                          ? "badge-err"
                          : "badge-warn"
                      }`}
                    >
                      {domain.verification_status}
                    </span>
                    <span className="badge badge-muted mono">SSL: {domain.ssl_status}</span>
                  </div>

                  <div style={{ display: "flex", gap: 6 }}>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={verifyingId === domain.id}
                      onClick={() => void handleVerify(domain.id)}
                    >
                      {verifyingId === domain.id ? "Checking…" : "Verify DNS"}
                    </button>
                    {confirmRemoveId === domain.id ? (
                      <>
                        <button
                          type="button"
                          className="btn btn-danger btn-sm"
                          disabled={removingId === domain.id}
                          onClick={() => void handleRemove(domain.id)}
                        >
                          {removingId === domain.id ? "Removing…" : "Confirm"}
                        </button>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          disabled={removingId === domain.id}
                          onClick={() => setConfirmRemoveId(null)}
                        >
                          Cancel
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        disabled={removingId === domain.id}
                        onClick={() => setConfirmRemoveId(domain.id)}
                      >
                        Remove
                      </button>
                    )}
                  </div>
                </div>

                <div className="kv-list" style={{ marginTop: 10 }}>
                  <div className="kv-row">
                    <span>CNAME Target</span>
                    <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      <code>{domain.cname_target}</code>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        style={{ height: 24, padding: "0 6px", fontSize: 11 }}
                        onClick={() => void onCopy(`cname-${domain.id}`, domain.cname_target)}
                      >
                        {copiedKey === `cname-${domain.id}` ? "Copied" : "Copy"}
                      </button>
                    </div>
                  </div>

                  {domain.verification_data?.txt_name && domain.verification_data?.txt_value && (
                    <div className="kv-row">
                      <span>TXT ({domain.verification_data.txt_name})</span>
                      <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                        <code>{domain.verification_data.txt_value}</code>
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          style={{ height: 24, padding: "0 6px", fontSize: 11 }}
                          onClick={() =>
                            void onCopy(`txt-${domain.id}`, domain.verification_data.txt_value!)
                          }
                        >
                          {copiedKey === `txt-${domain.id}` ? "Copied" : "Copy"}
                        </button>
                      </div>
                    </div>
                  )}
                </div>

                {domain.verification_error && (
                  <div className="banner banner-error" style={{ marginTop: 10, marginBottom: 0 }}>
                    {domain.verification_error}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function EnvVarsTab({
  projectId,
  envVars,
  onSaveEnvVar,
  onDeleteEnvVar,
}: {
  projectId: string;
  envVars: EnvVarRecord[];
  onSaveEnvVar: (
    projectId: string,
    key: string,
    value: string,
    environment: EnvVarScope,
  ) => Promise<void>;
  onDeleteEnvVar: (projectId: string, envId: string) => Promise<void>;
}) {
  const [keyName, setKeyName] = useState("");
  const [value, setValue] = useState("");
  const [showValue, setShowValue] = useState(false);
  const [environment, setEnvironment] = useState<EnvVarScope>("all");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [confirmRemoveId, setConfirmRemoveId] = useState<string | null>(null);
  const [removingId, setRemovingId] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      await onSaveEnvVar(projectId, keyName.trim().toUpperCase(), value, environment);
      setKeyName("");
      setValue("");
      setShowValue(false);
    } catch (reason) {
      setError(
        reason instanceof Error ? reason.message : "Could not save environment variable.",
      );
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(envId: string) {
    setRemovingId(envId);
    setError("");
    try {
      await onDeleteEnvVar(projectId, envId);
      setConfirmRemoveId(null);
    } catch (reason) {
      setError(
        reason instanceof Error ? reason.message : "Could not remove environment variable.",
      );
    } finally {
      setRemovingId(null);
    }
  }

  return (
    <div className="wb-grid animate-in">
      <div className="panel">
        <div className="panel-head">
          <div>
            <h2 className="panel-title">Add Build Variable</h2>
            <p className="panel-sub">
              Encrypted at rest with Fernet AES and scrubbed automatically from build logs
            </p>
          </div>
        </div>

        {error && (
          <div className="banner banner-error" role="alert">
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit}>
          <div className="field">
            <label className="field-label" htmlFor="env-var-key">
              Variable Key
              <span className="field-opt">UPPERCASE + UNDERSCORES</span>
            </label>
            <input
              id="env-var-key"
              className="input input-mono"
              value={keyName}
              onChange={(event) => setKeyName(event.target.value.toUpperCase())}
              placeholder="e.g. VITE_API_URL"
              pattern="[A-Z_][A-Z0-9_]{0,127}"
              maxLength={128}
              required
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="env-var-value">
              Secret Value
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                style={{ height: 20, padding: "0 4px", fontSize: 11 }}
                onClick={() => setShowValue((prev) => !prev)}
              >
                {showValue ? "Hide" : "Show"}
              </button>
            </label>
            <input
              id="env-var-value"
              className="input input-mono"
              type={showValue ? "text" : "password"}
              value={value}
              onChange={(event) => setValue(event.target.value)}
              placeholder="Enter secret or config value"
              maxLength={4096}
              required
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="env-var-scope">
              Environment Scope
            </label>
            <select
              id="env-var-scope"
              className="select"
              value={environment}
              onChange={(event) => setEnvironment(event.target.value as EnvVarScope)}
            >
              <option value="all">All builds (default)</option>
              <option value="production">Production only</option>
              <option value="preview">Preview only</option>
            </select>
          </div>

          <div className="banner banner-info" style={{ marginBottom: 16 }}>
            <span style={{ fontSize: 12 }}>
              Values are write-once in the dashboard, injected only via disposable container{" "}
              <code>--env-file</code> flags during builds, and replaced with{" "}
              <code>[REDACTED]</code> in captured logs.
            </span>
          </div>

          <button
            type="submit"
            className="btn btn-signal"
            style={{ width: "100%" }}
            disabled={saving}
          >
            {saving ? "Encrypting & saving…" : "Save encrypted variable →"}
          </button>
        </form>
      </div>

      <div className="panel">
        <div className="panel-head">
          <div>
            <h2 className="panel-title">Configured Variables</h2>
            <p className="panel-sub">Plaintext values are never returned to the browser</p>
          </div>
          <span className="badge badge-muted tabular">{envVars.length} stored</span>
        </div>

        {envVars.length === 0 ? (
          <p className="hint">No environment variables configured for this project yet.</p>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {envVars.map((item) => (
              <div
                key={item.id}
                style={{
                  border: "1px solid var(--border)",
                  borderRadius: "var(--radius-md)",
                  padding: "12px 14px",
                  background: "var(--bg-canvas)",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 10,
                  flexWrap: "wrap",
                }}
              >
                <div style={{ minWidth: 0 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 7, flexWrap: "wrap" }}>
                    <code className="mono" style={{ fontWeight: 700, fontSize: 13 }}>
                      {item.key}
                    </code>
                    <span className="badge badge-signal mono">{item.environment}</span>
                  </div>
                  <div className="hint mono" style={{ marginTop: 4 }}>
                    Value: {item.masked_value} · Updated {formatTimestamp(item.updated_at)}
                  </div>
                </div>

                <div style={{ display: "flex", gap: 6 }}>
                  {confirmRemoveId === item.id ? (
                    <>
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        disabled={removingId === item.id}
                        onClick={() => void handleDelete(item.id)}
                      >
                        {removingId === item.id ? "Removing…" : "Confirm"}
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        disabled={removingId === item.id}
                        onClick={() => setConfirmRemoveId(null)}
                      >
                        Cancel
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      disabled={removingId === item.id}
                      onClick={() => setConfirmRemoveId(item.id)}
                    >
                      Remove
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function BuildPlanEditor({
  project,
  building,
  onSave,
  onBuild,
}: {
  project: Project;
  building: boolean;
  onSave: (config: BuildConfig) => Promise<void>;
  onBuild: () => void;
}) {
  const initial = project.build_config!;
  const scripts = project.analysis?.available_scripts ?? [];
  const packageManager = project.analysis?.package_manager;

  const [installCommand, setInstallCommand] = useState(initial.install_command ?? "");
  const [buildScript, setBuildScript] = useState(initial.build_script ?? "");
  const [testScript, setTestScript] = useState(initial.test_script ?? "");
  const [outputDirectory, setOutputDirectory] = useState(initial.output_directory);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [saveSuccess, setSaveSuccess] = useState(false);

  const installOptions: Record<string, string[]> = {
    npm: ["npm ci", "npm install"],
    pnpm: ["pnpm install --frozen-lockfile", "pnpm install"],
    yarn: ["yarn install --frozen-lockfile", "yarn install"],
  };

  async function handleSave(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setSaveError("");
    setSaveSuccess(false);
    try {
      await onSave({
        install_command: installCommand || null,
        build_script: buildScript || null,
        test_script: testScript || null,
        output_directory: outputDirectory,
      });
      setDirty(false);
      setSaveSuccess(true);
    } catch (reason) {
      setSaveError(
        reason instanceof Error ? reason.message : "Could not save this build plan.",
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={handleSave}>
      {packageManager && (
        <div className="field">
          <label className="field-label" htmlFor="cfg-install">
            Install command
            <span className="field-opt">{packageManager.toUpperCase()}</span>
          </label>
          <select
            id="cfg-install"
            className="select select-mono"
            value={installCommand}
            onChange={(e) => {
              setInstallCommand(e.target.value);
              setDirty(true);
              setSaveSuccess(false);
            }}
          >
            {(installOptions[packageManager] ?? []).map((cmd) => (
              <option key={cmd} value={cmd}>
                {cmd}
              </option>
            ))}
          </select>
        </div>
      )}

      {scripts.length > 0 && (
        <div className="field">
          <label className="field-label" htmlFor="cfg-build-script">
            Build script
          </label>
          <select
            id="cfg-build-script"
            className="select select-mono"
            required={project.analysis?.framework !== "static-html"}
            value={buildScript}
            onChange={(e) => {
              setBuildScript(e.target.value);
              setDirty(true);
              setSaveSuccess(false);
            }}
          >
            <option value="">Select a script</option>
            {scripts.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </div>
      )}

      {scripts.length > 0 && (
        <div className="field">
          <label className="field-label" htmlFor="cfg-test-script">
            Test script
            <span className="field-opt">OPTIONAL</span>
          </label>
          <select
            id="cfg-test-script"
            className="select select-mono"
            value={testScript}
            onChange={(e) => {
              setTestScript(e.target.value);
              setDirty(true);
              setSaveSuccess(false);
            }}
          >
            <option value="">Skip tests</option>
            {scripts.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </div>
      )}

      <div className="field">
        <label className="field-label" htmlFor="cfg-output-dir">
          Output directory
          <span className="field-opt">RELATIVE PATH</span>
        </label>
        <input
          id="cfg-output-dir"
          className="input input-mono"
          value={outputDirectory}
          onChange={(e) => {
            setOutputDirectory(e.target.value);
            setDirty(true);
            setSaveSuccess(false);
          }}
          required
          maxLength={180}
        />
        <div className="hint">
          Only detected package.json scripts and safe workspace-relative output paths are permitted.
        </div>
      </div>

      {saveError && (
        <div className="banner banner-error" role="alert">
          {saveError}
        </div>
      )}
      {saveSuccess && !dirty && (
        <div className="banner banner-success" role="status">
          Build plan saved and ready to run.
        </div>
      )}

      <div style={{ display: "flex", gap: 10, marginTop: 18 }}>
        <button
          type="submit"
          className="btn btn-secondary"
          disabled={saving || !dirty}
          style={{ flex: 1 }}
        >
          {saving ? "Saving…" : dirty ? "Save changes" : "Saved"}
        </button>
        <button
          type="button"
          className="btn btn-primary"
          disabled={dirty || saving || building}
          onClick={onBuild}
          style={{ flex: 1.4 }}
        >
          {building ? "Queuing…" : "Build project →"}
        </button>
      </div>
    </form>
  );
}

function CloudflareDeployPanel({
  buildId,
  defaultSiteName,
  busy,
  disabled,
  onDeploy,
}: {
  buildId: string;
  defaultSiteName: string;
  busy: boolean;
  disabled: boolean;
  onDeploy: (projectName: string, environment: DeploymentEnvironment) => void;
}) {
  const [siteName, setSiteName] = useState(defaultSiteName);
  const [environment, setEnvironment] = useState<DeploymentEnvironment>("production");
  const id = useId();

  useEffect(() => {
    if (!siteName && defaultSiteName) {
      setSiteName(defaultSiteName);
    }
  }, [defaultSiteName, siteName]);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    onDeploy(siteName, environment);
  }

  return (
    <form onSubmit={handleSubmit}>
      <div className="banner banner-info" style={{ marginBottom: 16 }}>
        <span>
          Deploying validated artifact from build{" "}
          <code className="mono">#{buildId.slice(0, 8)}</code>
        </span>
      </div>

      <div className="field">
        <label className="field-label" htmlFor={`cf-site-${id}`}>
          Cloudflare Pages site name
          <span className="field-opt">LOWERCASE + HYPHENS</span>
        </label>
        <input
          id={`cf-site-${id}`}
          className="input input-mono"
          value={siteName}
          onChange={(e) => setSiteName(e.target.value)}
          placeholder="e.g. my-portfolio-site"
          pattern="[a-z0-9]([a-z0-9-]{0,56}[a-z0-9])?"
          maxLength={58}
          required
        />
        {siteName && (
          <div className="hint mono">
            Target:{" "}
            {environment === "production"
              ? `https://${siteName}.pages.dev`
              : `https://deployai-preview.${siteName}.pages.dev`}
          </div>
        )}
      </div>

      <div className="field">
        <span className="field-label">Environment</span>
        <div className="seg-tabs" style={{ width: "100%", display: "grid", gridTemplateColumns: "1fr 1fr" }}>
          <button
            type="button"
            className={`seg-tab ${environment === "production" ? "active" : ""}`}
            onClick={() => setEnvironment("production")}
            disabled={busy || disabled}
          >
            Production
          </button>
          <button
            type="button"
            className={`seg-tab ${environment === "preview" ? "active" : ""}`}
            onClick={() => setEnvironment("preview")}
            disabled={busy || disabled}
          >
            Preview (deployai-preview)
          </button>
        </div>
        <div className="hint">
          {environment === "production"
            ? "Creates the Cloudflare Pages project if needed and publishes directly to its production URL."
            : "Deploys a non-production preview to the deployai-preview branch."}
        </div>
      </div>

      <button
        type="submit"
        className="btn btn-signal"
        style={{ width: "100%", marginTop: 8 }}
        disabled={busy || disabled}
      >
        {busy
          ? "Queuing deployment…"
          : disabled
          ? "Deployment in progress…"
          : environment === "production"
          ? "Deploy to Production →"
          : "Deploy Preview →"}
      </button>
    </form>
  );
}
