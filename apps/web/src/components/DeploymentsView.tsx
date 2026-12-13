"use client";

import { formatTimestamp } from "@/lib/api";
import type { CloudflareStatus, Project } from "@/types/deployai";

type DeploymentsViewProps = {
  projects: Project[];
  cloudflareStatus: CloudflareStatus;
  onOpenProject: (projectId: string) => void;
};

export function DeploymentsView({
  projects,
  cloudflareStatus,
  onOpenProject,
}: DeploymentsViewProps) {
  const rows = projects.flatMap((project) =>
    project.builds.flatMap((build) =>
      build.deployments.map((deployment) => ({ project, build, deployment })),
    ),
  );

  return (
    <div className="animate-in">
      <div className="page-head">
        <div>
          <div className="eyebrow">Edge Publishing</div>
          <h1 className="page-title">Cloudflare Deployments</h1>
          <p className="page-sub">
            Production and preview rollouts published via Wrangler.
          </p>
        </div>
        <span
          className={`badge ${
            cloudflareStatus.configured ? "badge-ok" : "badge-warn"
          }`}
        >
          {cloudflareStatus.configured ? "Cloudflare ready" : "Credentials missing"}
        </span>
      </div>

      {!cloudflareStatus.configured && (
        <div className="banner banner-info">{cloudflareStatus.message}</div>
      )}

      {rows.length === 0 ? (
        <div className="empty-state">
          <h3>No Cloudflare deployments yet</h3>
          <p>
            After a build succeeds, open the project&apos;s Cloudflare Deployments tab to publish to Production or Preview.
          </p>
        </div>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Site Name</th>
                <th>Project</th>
                <th>Branch</th>
                <th>Build</th>
                <th>Status</th>
                <th>Created</th>
                <th style={{ textAlign: "right" }}>URL</th>
              </tr>
            </thead>
            <tbody>
              {rows.map(({ project, build, deployment }) => (
                <tr key={deployment.id}>
                  <td style={{ fontWeight: 700 }}>{deployment.project_name}</td>
                  <td>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ padding: "0 4px", height: "auto" }}
                      onClick={() => onOpenProject(project.id)}
                    >
                      {project.name}
                    </button>
                  </td>
                  <td>
                    <span className="badge badge-muted mono">{deployment.branch}</span>
                  </td>
                  <td className="mono tabular">#{build.id.slice(0, 8)}</td>
                  <td>
                    <span
                      className={`badge ${
                        deployment.status === "succeeded"
                          ? "badge-ok"
                          : deployment.status === "failed"
                          ? "badge-err"
                          : "badge-warn"
                      }`}
                    >
                      {deployment.status}
                    </span>
                  </td>
                  <td className="tabular" style={{ color: "var(--ink-muted)" }}>
                    {formatTimestamp(deployment.created_at)}
                  </td>
                  <td style={{ textAlign: "right" }}>
                    {deployment.deployment_url ? (
                      <a
                        href={deployment.deployment_url}
                        target="_blank"
                        rel="noreferrer"
                        className="btn btn-secondary btn-sm"
                        style={{ textDecoration: "none" }}
                      >
                        Visit ↗
                      </a>
                    ) : (
                      <span style={{ color: "var(--ink-muted)" }}>—</span>
                    )}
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
