"use client";

import { useEffect, useState } from "react";

import { formatStageName, formatTimestamp } from "@/lib/api";
import type {
  AIProvider,
  AIStatus,
  Build,
  BuildConfig,
  BuildConfigSuggestion,
  BuildStage,
} from "@/types/deployai";
import { MarkdownRenderer } from "./MarkdownRenderer";

const PIPELINE_STAGES = [
  "validating",
  "preparing",
  "installing",
  "testing",
  "building",
  "validating_artifacts",
];

type PipelineStepperProps = {
  builds: Build[];
  aiProvider: AIProvider;
  aiStatus: AIStatus;
  aiBusyKey: string | null;
  aiResults: Record<string, string>;
  aiErrors: Record<string, string>;
  aiSuggestions: Record<string, BuildConfigSuggestion>;
  downloadingBuild: string | null;
  onCancelBuild: (buildId: string) => void;
  onDownloadArtifact: (buildId: string, artifactUrl: string) => void;
  onRequestDiagnosis: (buildId: string) => void;
  onRequestConfigSuggestion: (buildId: string) => void;
  onApplySuggestedConfig: (projectId: string, config: BuildConfig) => Promise<void>;
};

export function PipelineStepper({
  builds,
  aiProvider,
  aiStatus,
  aiBusyKey,
  aiResults,
  aiErrors,
  aiSuggestions,
  downloadingBuild,
  onCancelBuild,
  onDownloadArtifact,
  onRequestDiagnosis,
  onRequestConfigSuggestion,
  onApplySuggestedConfig,
}: PipelineStepperProps) {
  const [selectedBuildId, setSelectedBuildId] = useState<string>(builds[0]?.id ?? "");
  const [selectedStageName, setSelectedStageName] = useState<string>(PIPELINE_STAGES[0]);
  const [copied, setCopied] = useState(false);
  const [applyingSuggestion, setApplyingSuggestion] = useState(false);

  const activeBuild = builds.find((b) => b.id === selectedBuildId) ?? builds[0] ?? null;

  useEffect(() => {
    if (!builds.some((b) => b.id === selectedBuildId) && builds[0]) {
      setSelectedBuildId(builds[0].id);
    }
  }, [builds, selectedBuildId]);

  useEffect(() => {
    if (!activeBuild) return;
    if (activeBuild.current_stage) {
      setSelectedStageName(activeBuild.current_stage);
      return;
    }
    const failed = activeBuild.stages.find((s) => s.status === "failed");
    if (failed) {
      setSelectedStageName(failed.name);
      return;
    }
    const lastExecuted = [...activeBuild.stages].reverse().find((s) => s.log || s.error);
    if (lastExecuted) {
      setSelectedStageName(lastExecuted.name);
    }
  }, [activeBuild?.id, activeBuild?.current_stage, activeBuild?.status]);

  if (!activeBuild) {
    return (
      <div className="empty-state">
        <h3>No builds queued yet</h3>
        <p>
          Review your build plan in the Overview tab, then click <strong>Build project</strong> to execute the isolated 6-stage pipeline.
        </p>
      </div>
    );
  }

  const stageMap = new Map<string, BuildStage>(
    activeBuild.stages.map((stage) => [stage.name, stage]),
  );
  const selectedStage = stageMap.get(selectedStageName) ?? null;
  const isRunning = activeBuild.status === "running" || activeBuild.status === "queued";

  function badgeClass(status: string) {
    if (status === "succeeded") return "badge-ok";
    if (status === "failed") return "badge-err";
    if (status === "running" || status === "queued") return "badge-warn";
    return "badge-muted";
  }

  async function copyLogs() {
    const content = selectedStage?.log || selectedStage?.error || "";
    if (!content) return;
    await navigator.clipboard.writeText(content).catch(() => null);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  }

  return (
    <div className="pipeline-shell animate-in">
      <div className="panel" style={{ padding: "16px 20px" }}>
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 12,
            flexWrap: "wrap",
          }}
        >
          <div className="build-selector">
            {builds.map((build, idx) => (
              <button
                key={build.id}
                type="button"
                className={`build-chip ${build.id === activeBuild.id ? "active" : ""}`}
                onClick={() => setSelectedBuildId(build.id)}
              >
                <span
                  className={`dot ${
                    build.status === "succeeded"
                      ? "ok"
                      : build.status === "failed"
                      ? "err"
                      : build.status === "running" || build.status === "queued"
                      ? "warn"
                      : ""
                  }`}
                  style={
                    build.status === "cancelled"
                      ? { background: "#9ca3af" }
                      : undefined
                  }
                />
                <span className="mono tabular">#{build.id.slice(0, 8)}</span>
                {idx === 0 && <span style={{ opacity: 0.75 }}>(latest)</span>}
              </button>
            ))}
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <span className={`badge ${badgeClass(activeBuild.status)}`}>
              {activeBuild.cancel_requested ? "Cancelling" : activeBuild.status}
              {activeBuild.current_stage ? ` · ${formatStageName(activeBuild.current_stage)}` : ""}
            </span>

            {activeBuild.commit_sha && (
              <span className="badge badge-muted mono">
                commit {activeBuild.commit_sha.slice(0, 7)}
              </span>
            )}

            {(activeBuild.status === "queued" || activeBuild.status === "running") &&
              !activeBuild.cancel_requested && (
                <button
                  type="button"
                  className="btn btn-danger btn-sm"
                  onClick={() => onCancelBuild(activeBuild.id)}
                >
                  Cancel build
                </button>
              )}

            {activeBuild.artifact_available && activeBuild.artifact_url && (
              <button
                type="button"
                className="btn btn-signal btn-sm"
                onClick={() => onDownloadArtifact(activeBuild.id, activeBuild.artifact_url!)}
                disabled={downloadingBuild === activeBuild.id}
              >
                {downloadingBuild === activeBuild.id ? "Preparing ZIP…" : "Download artifact ZIP"}
              </button>
            )}
          </div>
        </div>

        {isRunning && (
          <div className="progress-track" style={{ marginTop: 14 }}>
            <div className="progress-indeterminate" />
          </div>
        )}

        {activeBuild.error && (
          <div className="banner banner-error" style={{ marginTop: 14, marginBottom: 0 }}>
            <span>{activeBuild.error}</span>
          </div>
        )}
      </div>

      {/* 6-Stage Interactive Stepper */}
      <div className="stepper" role="tablist" aria-label="Pipeline stages">
        {PIPELINE_STAGES.map((stageName, index) => {
          const stage = stageMap.get(stageName);
          const status = stage?.status ?? (isRunning ? "pending" : "not run");
          const isSelected = selectedStageName === stageName;

          return (
            <button
              key={stageName}
              type="button"
              role="tab"
              aria-selected={isSelected}
              className={`step-node ${status} ${isSelected ? "selected" : ""}`}
              onClick={() => setSelectedStageName(stageName)}
            >
              <div className="step-num">
                <span>0{index + 1}</span>
                <span
                  className={`dot ${
                    status === "succeeded"
                      ? "ok"
                      : status === "failed"
                      ? "err"
                      : status === "running"
                      ? "warn"
                      : ""
                  }`}
                  style={
                    status === "pending" || status === "skipped" || status === "cancelled" || status === "not run"
                      ? { background: "#cbd5e1", animation: "none" }
                      : undefined
                  }
                />
              </div>
              <div className="step-name">{formatStageName(stageName)}</div>
              <div className="step-state">{status}</div>
            </button>
          );
        })}
      </div>

      {/* Obsidian Log Terminal */}
      <div className="terminal">
        <div className="terminal-bar">
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <span style={{ color: "#f8fafc", fontWeight: 600 }}>
              {formatStageName(selectedStageName)}
            </span>
            <span>·</span>
            <span>{selectedStage?.status ?? "pending"}</span>
            {typeof selectedStage?.exit_code === "number" && (
              <>
                <span>·</span>
                <span>exit {selectedStage.exit_code}</span>
              </>
            )}
            {selectedStage?.started_at && (
              <>
                <span>·</span>
                <span>{formatTimestamp(selectedStage.started_at)}</span>
              </>
            )}
          </div>
          <button
            type="button"
            className="btn btn-sm"
            style={{
              height: 24,
              background: "#22262c",
              color: "#d1d5db",
              borderColor: "#343b45",
              fontSize: 11,
            }}
            onClick={() => void copyLogs()}
            disabled={!selectedStage?.log && !selectedStage?.error}
          >
            {copied ? "Copied" : "Copy output"}
          </button>
        </div>

        {selectedStage?.error && (
          <div
            style={{
              padding: "10px 16px",
              background: "rgba(220, 38, 38, 0.14)",
              borderBottom: "1px solid rgba(220, 38, 38, 0.3)",
              color: "#fca5a5",
              fontSize: 12,
              fontFamily: "var(--font-mono), monospace",
            }}
          >
            Error: {selectedStage.error}
          </div>
        )}

        <pre className="terminal-body">
          {selectedStage?.log
            ? selectedStage.log
            : selectedStage
            ? `Stage "${formatStageName(selectedStageName)}" completed with status: ${selectedStage.status}.`
            : "Waiting for this stage to execute…"}
        </pre>
      </div>

      {/* Failed Build AI Diagnosis */}
      {activeBuild.status === "failed" && (
        <div className="panel">
          <div className="panel-head" style={{ marginBottom: 8 }}>
            <div>
              <h3 className="panel-title">AI Failure Diagnosis</h3>
              <p className="panel-sub">
                {aiProvider === "groq"
                  ? "Sends classified error categories and metadata to Groq (never source code or raw logs)."
                  : "Analyzes sanitized log excerpts locally using Ollama."}
              </p>
            </div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={aiBusyKey !== null || !aiStatus[aiProvider].configured}
                onClick={() => onRequestConfigSuggestion(activeBuild.id)}
              >
                {aiBusyKey === `suggest-${activeBuild.id}`
                  ? "Analyzing fix…"
                  : "Suggest config fix"}
              </button>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={aiBusyKey !== null || !aiStatus[aiProvider].configured}
                onClick={() => onRequestDiagnosis(activeBuild.id)}
              >
                {aiBusyKey === `build-${activeBuild.id}`
                  ? "Diagnosing…"
                  : `Diagnose with ${aiProvider === "ollama" ? "Ollama" : "Groq"}`}
              </button>
            </div>
          </div>

          {(aiErrors[`build-${activeBuild.id}`] || aiErrors[`suggest-${activeBuild.id}`]) && (
            <div className="banner banner-error" style={{ marginTop: 10, marginBottom: 0 }}>
              {aiErrors[`build-${activeBuild.id}`] || aiErrors[`suggest-${activeBuild.id}`]}
            </div>
          )}

          {aiResults[`build-${activeBuild.id}`] && (
            <div className="ai-box">
              <MarkdownRenderer content={aiResults[`build-${activeBuild.id}`]} />
            </div>
          )}

          {aiSuggestions[activeBuild.id] && (
            <div className="ai-box" style={{ marginTop: 12 }}>
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 10,
                  flexWrap: "wrap",
                  marginBottom: 8,
                }}
              >
                <strong style={{ fontSize: 13 }}>
                  Validated Config Proposal (Requires Approval)
                </strong>
                <button
                  type="button"
                  className="btn btn-signal btn-sm"
                  disabled={applyingSuggestion}
                  onClick={async () => {
                    const suggestion = aiSuggestions[activeBuild.id];
                    setApplyingSuggestion(true);
                    try {
                      await onApplySuggestedConfig(
                        suggestion.project_id,
                        suggestion.suggested_config,
                      );
                    } finally {
                      setApplyingSuggestion(false);
                    }
                  }}
                >
                  {applyingSuggestion ? "Applying…" : "Apply suggested config"}
                </button>
              </div>
              <p className="hint" style={{ marginTop: 0, marginBottom: 10 }}>
                {aiSuggestions[activeBuild.id].rationale}
              </p>
              <div className="kv-list">
                {(
                  [
                    ["Install command", "install_command"],
                    ["Build script", "build_script"],
                    ["Test script", "test_script"],
                    ["Output directory", "output_directory"],
                  ] as const
                ).map(([label, field]) => {
                  const before = aiSuggestions[activeBuild.id].current_config[field] ?? "—";
                  const after = aiSuggestions[activeBuild.id].suggested_config[field] ?? "—";
                  return (
                    <div className="kv-row" key={field}>
                      <span>{label}</span>
                      <code>
                        {before === after ? after : `${before}  →  ${after}`}
                      </code>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
