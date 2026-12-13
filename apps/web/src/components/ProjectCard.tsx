"use client";

import { formatFramework, formatRelativeDate } from "@/lib/api";
import type { Project } from "@/types/deployai";

type ProjectCardProps = {
  project: Project;
  index: number;
  onOpen: (projectId: string) => void;
};

export function ProjectCard({ project, index, onOpen }: ProjectCardProps) {
  const latestBuild = project.builds[0] ?? null;
  const liveDeployment = project.builds
    .flatMap((build) => build.deployments)
    .find((deployment) => deployment.status === "succeeded" && deployment.deployment_url);

  let statusClass = "badge-muted";
  let statusText = "No source";
  if (latestBuild) {
    if (latestBuild.status === "succeeded") {
      statusClass = "badge-ok";
      statusText = "Build passed";
    } else if (latestBuild.status === "failed") {
      statusClass = "badge-err";
      statusText = "Build failed";
    } else if (latestBuild.status === "running" || latestBuild.status === "queued") {
      statusClass = "badge-warn";
      statusText = latestBuild.cancel_requested ? "Cancelling" : latestBuild.status;
    } else {
      statusClass = "badge-muted";
      statusText = latestBuild.status;
    }
  } else if (project.analysis) {
    statusClass = project.analysis.supported ? "badge-signal" : "badge-warn";
    statusText = project.analysis.supported ? "Ready to build" : "Unsupported";
  }

  return (
    <button
      type="button"
      className="p-card"
      style={{ animationDelay: `${Math.min(index * 40, 240)}ms` }}
      onClick={() => onOpen(project.id)}
    >
      <div className="p-card-top">
        <div style={{ display: "flex", alignItems: "center", gap: 11, minWidth: 0, flex: 1 }}>
          <div className="p-avatar">{project.name.charAt(0).toUpperCase()}</div>
          <div className="p-title-wrap">
            <h3 className="p-title">{project.name}</h3>
            <div className="p-meta">
              {project.source_filename ?? "Awaiting source upload"} · {formatRelativeDate(project.created_at)}
            </div>
          </div>
        </div>
        <span className={`badge ${statusClass}`}>{statusText}</span>
      </div>

      <div className="p-card-specs">
        <div>
          <div className="p-spec-label">Stack</div>
          <div className="p-spec-val">
            {project.analysis ? formatFramework(project.analysis.framework) : "—"}
          </div>
        </div>
        <div>
          <div className="p-spec-label">Output</div>
          <div className="p-spec-val mono">
            {project.build_config?.output_directory ?? project.analysis?.output_directory ?? "—"}
          </div>
        </div>
      </div>

      <div className="p-card-foot">
        <span className="mono tabular" style={{ fontSize: 11 }}>
          #{project.id.slice(0, 8)}
          {liveDeployment?.deployment_url ? " · Live on Pages" : ""}
        </span>
        <span className="p-open-cta">
          Open workbench
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2">
            <path d="M5 12h14M13 5l7 7-7 7" />
          </svg>
        </span>
      </div>
    </button>
  );
}
