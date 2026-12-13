"use client";

import type { AIProvider, AIStatus, Project, WorkerStatus, WorkspaceView } from "@/types/deployai";

type TopbarProps = {
  activeView: WorkspaceView;
  selectedProject: Project | null;
  onClearProject: () => void;
  onSelectView: (view: WorkspaceView) => void;
  apiConnected: boolean;
  workerStatus: WorkerStatus;
  aiProvider: AIProvider;
  aiStatus: AIStatus;
  onChangeAIProvider: (provider: AIProvider) => void;
  managedAuthEnabled: boolean;
  userEmail: string;
  signingOut: boolean;
  onSignOut: () => void;
  onOpenMobileMenu: () => void;
};

const VIEW_LABELS: Record<WorkspaceView, string> = {
  projects: "Projects",
  builds: "Pipelines",
  deployments: "Deployments",
  system: "System & AI",
};

export function Topbar({
  activeView,
  selectedProject,
  onClearProject,
  onSelectView,
  apiConnected,
  workerStatus,
  aiProvider,
  aiStatus,
  onChangeAIProvider,
  managedAuthEnabled,
  userEmail,
  signingOut,
  onSignOut,
  onOpenMobileMenu,
}: TopbarProps) {
  return (
    <header className="topbar">
      <div className="topbar-left">
        <button
          type="button"
          className="mobile-menu-btn"
          onClick={onOpenMobileMenu}
          aria-label="Open navigation menu"
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
            <line x1="3" y1="6" x2="21" y2="6" />
            <line x1="3" y1="12" x2="21" y2="12" />
            <line x1="3" y1="18" x2="21" y2="18" />
          </svg>
        </button>

        <nav className="crumbs" aria-label="Breadcrumb">
          <button
            type="button"
            onClick={() => {
              onClearProject();
              onSelectView("projects");
            }}
          >
            Workspace
          </button>
          <span>/</span>
          {selectedProject ? (
            <>
              <button type="button" onClick={onClearProject}>
                Projects
              </button>
              <span>/</span>
              <strong>{selectedProject.name}</strong>
            </>
          ) : (
            <strong>{VIEW_LABELS[activeView]}</strong>
          )}
        </nav>
      </div>

      <div className="topbar-right">
        <div className="ai-pill" title="Select AI provider for summaries and build diagnosis">
          <span>AI</span>
          <select
            aria-label="AI provider"
            value={aiProvider}
            onChange={(event) => onChangeAIProvider(event.target.value as AIProvider)}
          >
            <option value="ollama">Ollama · local</option>
            <option value="groq" disabled={!aiStatus.groq.configured}>
              Groq · cloud{aiStatus.groq.configured ? "" : " (no key)"}
            </option>
          </select>
        </div>

        <span className="health-chip hide-sm" title={workerStatus.message}>
          <span
            className={`dot ${
              !apiConnected
                ? "err"
                : workerStatus.state === "ready"
                ? "ok"
                : workerStatus.state === "docker_unavailable"
                ? "warn"
                : "err"
            }`}
          />
          {!apiConnected
            ? "API offline"
            : workerStatus.state === "ready"
            ? "Worker ready"
            : workerStatus.state === "docker_unavailable"
            ? "Docker unavailable"
            : "Worker offline"}
        </span>

        {managedAuthEnabled && (
          <div className="account-pill">
            <span className="account-email" title={userEmail || "Signed in"}>
              {userEmail || "Account"}
            </span>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={onSignOut}
              disabled={signingOut}
            >
              {signingOut ? "Signing out…" : "Sign out"}
            </button>
          </div>
        )}
      </div>
    </header>
  );
}
