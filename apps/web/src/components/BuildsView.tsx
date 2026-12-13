"use client";

import { formatFramework, formatTimestamp } from "@/lib/api";
import type { Project } from "@/types/deployai";

type BuildsViewProps = {
  projects: Project[];
  onOpenProject: (projectId: string) => void;
};

export function BuildsView({ projects, onOpenProject }: BuildsViewProps) {
  const rows = projects.flatMap((project) =>
    project.builds.map((build) => ({ project, build })),
  );

  return (
    <div className="animate-in">
      <div className="page-head">
        <div>
          <div className="eyebrow">Execution Queue</div>
          <h1 className="page-title">Pipelines</h1>
          <p className="page-sub">
            Recent build runs across all projects in your workspace.
          </p>
        </div>
      </div>

      {rows.length === 0 ? (
        <div className="empty-state">
          <h3>No build runs recorded</h3>
          <p>
            Open a project and trigger a build to watch live 6-stage Docker execution and artifact generation.
          </p>
        </div>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Build</th>
                <th>Project</th>
                <th>Stack</th>
                <th>Status</th>
                <th>Current Stage</th>
                <th>Started</th>
                <th style={{ textAlign: "right" }}>Action</th>
              </tr>
            </thead>
            <tbody>
              {rows.map(({ project, build }) => (
                <tr key={build.id}>
                  <td className="mono tabular">#{build.id.slice(0, 8)}</td>
                  <td style={{ fontWeight: 600 }}>{project.name}</td>
                  <td>
                    {project.analysis
                      ? formatFramework(project.analysis.framework)
                      : "—"}
                  </td>
                  <td>
                    <span
                      className={`badge ${
                        build.status === "succeeded"
                          ? "badge-ok"
                          : build.status === "failed"
                          ? "badge-err"
                          : build.status === "running" || build.status === "queued"
                          ? "badge-warn"
                          : "badge-muted"
                      }`}
                    >
                      {build.cancel_requested ? "Cancelling" : build.status}
                    </span>
                  </td>
                  <td className="mono" style={{ fontSize: 12 }}>
                    {build.current_stage ? build.current_stage.replaceAll("_", " ") : "—"}
                  </td>
                  <td className="tabular" style={{ color: "var(--ink-muted)" }}>
                    {formatTimestamp(build.started_at ?? build.created_at)}
                  </td>
                  <td style={{ textAlign: "right" }}>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => onOpenProject(project.id)}
                    >
                      Inspect
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
