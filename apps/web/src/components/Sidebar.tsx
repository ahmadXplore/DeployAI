"use client";

import type { WorkerStatus, WorkspaceView } from "@/types/deployai";

type SidebarProps = {
  activeView: WorkspaceView;
  onNavigate: (view: WorkspaceView) => void;
  projectsCount: number;
  activeBuildsCount: number;
  deploymentsCount: number;
  apiConnected: boolean;
  workerStatus: WorkerStatus;
  managedAuthEnabled: boolean;
  mobileOpen: boolean;
  onCloseMobile: () => void;
};

export function Sidebar({
  activeView,
  onNavigate,
  projectsCount,
  activeBuildsCount,
  deploymentsCount,
  apiConnected,
  workerStatus,
  managedAuthEnabled,
  mobileOpen,
  onCloseMobile,
}: SidebarProps) {
  function selectView(view: WorkspaceView) {
    onNavigate(view);
    onCloseMobile();
  }

  return (
    <>
      {mobileOpen && (
        <div
          className="drawer-backdrop"
          style={{ zIndex: 18, background: "rgba(17,19,21,0.35)" }}
          onClick={onCloseMobile}
          aria-hidden="true"
        />
      )}
      <aside className={`rail ${mobileOpen ? "open" : ""}`} aria-label="Workspace navigation">
        <a
          className="rail-brand"
          href="/"
          onClick={(event) => {
            event.preventDefault();
            selectView("projects");
          }}
        >
          <span className="brand-mark">D</span>
          <span className="brand-text">
            <span className="brand-name">
              deploy<span>ai</span>
            </span>
            <span className="brand-sub">CI/CD Platform</span>
          </span>
        </a>

        <div className="rail-section-label">Workspace</div>
        <nav className="rail-nav">
          <button
            type="button"
            className={`rail-link ${activeView === "projects" ? "active" : ""}`}
            onClick={() => selectView("projects")}
          >
            <span className="rail-link-left">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <rect x="3" y="3" width="7" height="7" rx="1.5" />
                <rect x="14" y="3" width="7" height="7" rx="1.5" />
                <rect x="3" y="14" width="7" height="7" rx="1.5" />
                <rect x="14" y="14" width="7" height="7" rx="1.5" />
              </svg>
              Projects
            </span>
            <span className="rail-count tabular">{projectsCount}</span>
          </button>

          <button
            type="button"
            className={`rail-link ${activeView === "builds" ? "active" : ""}`}
            onClick={() => selectView("builds")}
          >
            <span className="rail-link-left">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M12 2v4M12 18v4M4.93 4.93l2.83 2.83M16.24 16.24l2.83 2.83M2 12h4M18 12h4M4.93 19.07l2.83-2.83M16.24 7.76l2.83-2.83" />
              </svg>
              Pipelines
            </span>
            {activeBuildsCount > 0 && (
              <span className="rail-count tabular" style={{ color: "#fbbf24" }}>
                {activeBuildsCount} live
              </span>
            )}
          </button>

          <button
            type="button"
            className={`rail-link ${activeView === "deployments" ? "active" : ""}`}
            onClick={() => selectView("deployments")}
          >
            <span className="rail-link-left">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M22 12h-4l-3 9L9 3l-3 9H2" />
              </svg>
              Deployments
            </span>
            <span className="rail-count tabular">{deploymentsCount}</span>
          </button>

          <button
            type="button"
            className={`rail-link ${activeView === "system" ? "active" : ""}`}
            onClick={() => selectView("system")}
          >
            <span className="rail-link-left">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <circle cx="12" cy="12" r="3" />
                <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
              </svg>
              System &amp; AI
            </span>
          </button>
        </nav>

        <div className="rail-footer">
          <div className="rail-status-card" title={workerStatus.message}>
            <div className="rail-status-row">
              <span className="rail-status-left">
                <span className={`dot ${apiConnected ? "ok" : "err"}`} />
                API Plane
              </span>
              <span className="mono" style={{ fontSize: 10, color: apiConnected ? "#7ee7da" : "#fca5a5" }}>
                {apiConnected ? "ONLINE" : "DOWN"}
              </span>
            </div>
            <div className="rail-status-row">
              <span className="rail-status-left">
                <span
                  className={`dot ${
                    workerStatus.state === "ready"
                      ? "ok"
                      : workerStatus.state === "docker_unavailable"
                      ? "warn"
                      : "err"
                  }`}
                />
                Build Worker
              </span>
              <span className="mono" style={{ fontSize: 10, color: "#9ca3af" }}>
                {workerStatus.state === "ready"
                  ? "READY"
                  : workerStatus.state === "docker_unavailable"
                  ? "NO DOCKER"
                  : "OFFLINE"}
              </span>
            </div>
          </div>

          <div className="rail-mode-tag">
            <span>{managedAuthEnabled ? "NEON · 20M IDLE" : "LOCAL MODE"}</span>
            <span>v0.3.0</span>
          </div>
        </div>
      </aside>
    </>
  );
}
