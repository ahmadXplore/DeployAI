"use client";

import { useState } from "react";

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
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const rows = projects.flatMap((project) =>
    project.builds.flatMap((build) =>
      build.deployments.map((deployment) => ({ project, build, deployment })),
    ),
  );

  async function copyUrl(id: string, url: string) {
    await navigator.clipboard.writeText(url).catch(() => null);
    setCopiedId(id);
    window.setTimeout(() => setCopiedId(null), 1400);
  }

  return (
    <div className="animate-in">
      <div className="page-head">
        <div>
          <div className="eyebrow">Edge Publishing</div>
          <h1 className="page-title">Cloudflare Deployments</h1>
          <p className="page-sub">
            Production and preview rollouts published via Wrangler with live URL verification.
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
                <th>Health</th>
                <th>Created</th>
                <th style={{ textAlign: "right" }}>URL</th>
              </tr>
            </thead>
            <tbody>
              {rows.map(({ project, build, deployment }) => (
                <tr key={deployment.id}>
                  <td style={{ fontWeight: 700 }}>
                    {deployment.project_name}
                    {deployment.rollback_from_deployment_id && (
                      <span
                        className="badge badge-muted"
                        style={{ marginLeft: 6, fontSize: 10 }}
                      >
                        Rollback
                      </span>
                    )}
                  </td>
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
                  <td>
                    {deployment.verification_status === "verified" ? (
                      <span className="badge badge-signal tabular">
                        HTTP {deployment.http_status ?? 200}
                      </span>
                    ) : deployment.verification_status === "failed" ? (
                      <span className="badge badge-warn">Check failed</span>
                    ) : (
                      <span style={{ color: "var(--ink-muted)" }}>—</span>
                    )}
                  </td>
                  <td className="tabular" style={{ color: "var(--ink-muted)" }}>
                    {formatTimestamp(deployment.created_at)}
                  </td>
                  <td style={{ textAlign: "right" }}>
                    {deployment.deployment_url ? (
                      <div style={{ display: "inline-flex", gap: 6 }}>
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          onClick={() => void copyUrl(deployment.id, deployment.deployment_url!)}
                        >
                          {copiedId === deployment.id ? "Copied" : "Copy"}
                        </button>
                        <a
                          href={deployment.deployment_url}
                          target="_blank"
                          rel="noreferrer"
                          className="btn btn-secondary btn-sm"
                          style={{ textDecoration: "none" }}
                        >
                          Visit ↗
                        </a>
                      </div>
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
