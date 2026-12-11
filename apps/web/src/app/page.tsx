"use client";

import { ChangeEvent, FormEvent, useCallback, useEffect, useId, useState } from "react";

import { apiFetch } from "@/lib/api";
import { authClient } from "@/lib/auth/client";

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";
const managedAuthEnabled = process.env.NEXT_PUBLIC_DEPLOYAI_AUTH_MODE === "neon";

type Analysis = {
  framework: string;
  supported: boolean;
  package_manager: string | null;
  install_command: string | null;
  build_command: string | null;
  output_directory: string;
  confidence: number;
  warnings: string[];
  source_directory: string | null;
  available_scripts: string[];
};

type BuildConfig = {
  install_command: string | null;
  build_script: string | null;
  test_script: string | null;
  output_directory: string;
  updated_at?: string;
};

type BuildStage = {
  name: string;
  status: string;
  log: string;
  error: string | null;
};

type Deployment = {
  id: string;
  project_name: string;
  branch: string;
  status: string;
  deployment_url: string | null;
  error: string | null;
  log: string;
};

type DeploymentEnvironment = "production" | "preview";

type Build = {
  id: string;
  status: string;
  current_stage: string | null;
  error: string | null;
  cancel_requested: boolean;
  artifact_available: boolean;
  artifact_url: string | null;
  stages: BuildStage[];
  deployments: Deployment[];
};

type AIProvider = "ollama" | "groq";
type AIStatus = Record<AIProvider, { configured: boolean; model: string }>;

type Project = {
  id: string;
  name: string;
  created_at: string;
  source_filename: string | null;
  analysis: Analysis | null;
  build_config: BuildConfig | null;
  builds: Build[];
};

function prettyFramework(framework: string) {
  return framework
    .split("-")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

export default function Home() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [name, setName] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [githubRepository, setGitHubRepository] = useState("");
  const [githubBranch, setGitHubBranch] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [apiConnected, setApiConnected] = useState(false);
  const [workerStatus, setWorkerStatus] = useState({ state: "offline", message: "Start the build worker." });
  const [cloudflareStatus, setCloudflareStatus] = useState({ configured: false, message: "Cloudflare is not configured." });
  const [aiStatus, setAIStatus] = useState<AIStatus>({
    ollama: { configured: true, model: "llama3.2" },
    groq: { configured: false, model: "llama-3.3-70b-versatile" },
  });
  const [aiProvider, setAIProvider] = useState<AIProvider>("ollama");
  const [aiBusy, setAIBusy] = useState<string | null>(null);
  const [aiResults, setAIResults] = useState<Record<string, string>>({});
  const [aiErrors, setAIErrors] = useState<Record<string, string>>({});
  const [buildingProject, setBuildingProject] = useState<string | null>(null);
  const [deployingBuild, setDeployingBuild] = useState<string | null>(null);
  const [downloadingBuild, setDownloadingBuild] = useState<string | null>(null);
  const [userEmail, setUserEmail] = useState("");
  const [signingOut, setSigningOut] = useState(false);

  const refreshProjects = useCallback(async () => {
    try {
      const response = await apiFetch(`${API_URL}/api/v1/projects`, { cache: "no-store" });
      if (!response.ok) throw new Error(`Could not load projects (${response.status}).`);
      setProjects(await response.json());
      setApiConnected(true);
      const healthResponse = await fetch(`${API_URL}/health`, { cache: "no-store" });
      if (healthResponse.ok) {
        const health = await healthResponse.json();
        setWorkerStatus(health.worker ?? { state: "offline", message: "Worker status is unavailable." });
        setCloudflareStatus(health.cloudflare ?? { configured: false, message: "Cloudflare status is unavailable." });
        setAIStatus(health.ai ?? {
          ollama: { configured: true, model: "llama3.2" },
          groq: { configured: false, model: "llama-3.3-70b-versatile" },
        });
      }
      setError("");
    } catch (reason) {
      setApiConnected(false);
      setError(reason instanceof Error ? reason.message : "The DeployAI API is unavailable.");
    }
  }, []);

  useEffect(() => {
    void refreshProjects();
  }, [refreshProjects]);

  useEffect(() => {
    if (!managedAuthEnabled) return;
    let active = true;
    void authClient.getSession().then(({ data, error }) => {
      if (!active) return;
      if (error) {
        setError(error.message || "Could not load your account.");
        return;
      }
      setUserEmail(data?.user?.email ?? "");
    }).catch((reason: unknown) => {
      if (active) setError(reason instanceof Error ? reason.message : "Could not load your account.");
    });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!projects.some((project) => project.builds.some((build) =>
      ["queued", "running"].includes(build.status)
      || build.deployments.some((deployment) => ["queued", "running"].includes(deployment.status))
    ))) return;
    const timer = window.setInterval(() => void refreshProjects(), 2000);
    return () => window.clearInterval(timer);
  }, [projects, refreshProjects]);

  function chooseFile(event: ChangeEvent<HTMLInputElement>) {
    setFile(event.target.files?.[0] ?? null);
  }

  async function createProject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      if (file && githubRepository.trim()) {
        throw new Error("Choose either a ZIP file or a GitHub repository, not both.");
      }
      if (githubBranch.trim() && !githubRepository.trim()) {
        throw new Error("Enter a GitHub repository URL before specifying a branch.");
      }
      if (githubRepository.trim()) {
        const importResponse = await apiFetch(`${API_URL}/api/v1/projects/github`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            name,
            repository_url: githubRepository.trim(),
            branch: githubBranch.trim() || null,
          }),
        });
        if (!importResponse.ok) throw new Error(await responseMessage(importResponse));
      } else {
        const createResponse = await apiFetch(`${API_URL}/api/v1/projects`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name }),
        });
        if (!createResponse.ok) throw new Error(await responseMessage(createResponse));
        const project: Project = await createResponse.json();
        if (file) {
          const uploadResponse = await apiFetch(
            `${API_URL}/api/v1/projects/${project.id}/source?filename=${encodeURIComponent(file.name)}`,
            { method: "PUT", headers: { "Content-Type": "application/zip" }, body: file },
          );
          if (!uploadResponse.ok) throw new Error(await responseMessage(uploadResponse));
        }
      }
      setName("");
      setFile(null);
      setGitHubRepository("");
      setGitHubBranch("");
      const input = document.getElementById("project-zip") as HTMLInputElement | null;
      if (input) input.value = "";
      await refreshProjects();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Project creation failed.");
    } finally {
      setBusy(false);
    }
  }

  async function saveBuildConfig(projectId: string, config: BuildConfig) {
    const response = await apiFetch(`${API_URL}/api/v1/projects/${projectId}/build-config`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(config),
    });
    if (!response.ok) throw new Error(await responseMessage(response));
    await refreshProjects();
  }

  async function startBuild(projectId: string) {
    setBuildingProject(projectId);
    setError("");
    try {
      const response = await apiFetch(`${API_URL}/api/v1/projects/${projectId}/builds`, { method: "POST" });
      if (!response.ok) throw new Error(await responseMessage(response));
      await refreshProjects();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not queue the build.");
    } finally {
      setBuildingProject(null);
    }
  }

  async function cancelBuild(buildId: string) {
    try {
      const response = await apiFetch(`${API_URL}/api/v1/builds/${buildId}/cancel`, { method: "POST" });
      if (!response.ok) throw new Error(await responseMessage(response));
      await refreshProjects();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not cancel the build.");
    }
  }

  async function startDeployment(
    buildId: string,
    projectName: string,
    environment: DeploymentEnvironment,
  ) {
    setDeployingBuild(buildId);
    setError("");
    try {
      const response = await apiFetch(`${API_URL}/api/v1/builds/${buildId}/deployments`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ project_name: projectName, environment }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      await refreshProjects();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not queue the Cloudflare deployment.");
    } finally {
      setDeployingBuild(null);
    }
  }

  async function requestAI(key: string, path: string, resultField: "summary" | "diagnosis") {
    setAIBusy(key);
    setAIErrors((previous) => ({ ...previous, [key]: "" }));
    try {
      const response = await apiFetch(`${API_URL}${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: aiProvider }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const payload = await response.json();
      setAIResults((previous) => ({ ...previous, [key]: payload[resultField] }));
    } catch (reason) {
      setAIErrors((previous) => ({
        ...previous,
        [key]: reason instanceof Error ? reason.message : "The AI request failed.",
      }));
    } finally {
      setAIBusy(null);
    }
  }

  async function downloadArtifact(buildId: string, artifactUrl: string) {
    setDownloadingBuild(buildId);
    setError("");
    try {
      const response = await apiFetch(`${API_URL}${artifactUrl}`);
      if (!response.ok) throw new Error(await responseMessage(response));
      const objectUrl = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = objectUrl;
      link.download = `deployai-build-${buildId}.zip`;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not download the build artifact.");
    } finally {
      setDownloadingBuild(null);
    }
  }

  async function signOut() {
    setSigningOut(true);
    setError("");
    try {
      const { error: signOutError } = await authClient.signOut();
      if (signOutError) throw new Error(signOutError.message || "Could not sign out.");
      window.location.assign("/auth");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not sign out.");
      setSigningOut(false);
    }
  }

  return (
    <main className="shell">
      <aside className="sidebar">
        <a className="brand" href="/">
          <span className="brand-mark">D</span>
          <span>deploy<span className="brand-light">ai</span></span>
        </a>
        <div className="workspace-label">WORKSPACE</div>
        <button className="nav-item active"><span className="nav-icon">▦</span> Projects</button>
        <button className="nav-item" disabled><span className="nav-icon">◷</span> Deployments</button>
        <div className="sidebar-bottom">
          <div className="local-badge"><span /> {managedAuthEnabled ? "Managed accounts" : "Local development"}</div>
          <p>Early access<br />MVP foundation</p>
        </div>
      </aside>

      <section className="main-panel">
        <header className="topbar">
          <div className="breadcrumb">Workspace <span>/</span> Projects</div>
          <div className="topbar-right">
            <span className={apiConnected ? "status-dot" : "status-dot offline"} />
            {apiConnected ? "API connected" : "API unavailable"}
            {managedAuthEnabled && <span className="account-controls">
              <span className="account-email">{userEmail || "Account"}</span>
              <button className="text-button" onClick={() => void signOut()} disabled={signingOut}>
                {signingOut ? "Signing out…" : "Sign out"}
              </button>
            </span>}
            <span className="worker-indicator" title={workerStatus.message}>
              <span className={workerStatus.state === "ready" ? "status-dot" : "status-dot offline"} />
              {workerStatus.state === "ready" ? "Worker ready" : workerStatus.state === "docker_unavailable" ? "Docker unavailable" : "Worker offline"}
            </span>
          </div>
        </header>

        <div className="content">
          <div className="heading-row">
            <div>
              <div className="eyebrow">YOUR WORKSPACE</div>
              <h1>Projects</h1>
              <p className="subtitle">Bring your code. We’ll map the path to production.</p>
            </div>
            <div className="phase-pill"><span>PHASE 7</span> Accounts</div>
          </div>

          <section className="intro-card">
            <div className="intro-icon">✳</div>
            <div>
              <h2>Start with a project</h2>
              <p>Build supported static sites in Docker, then deploy validated artifacts to a Cloudflare Pages preview.</p>
            </div>
            <div className="intro-step"><strong>01</strong><span>Upload</span><i>→</i><strong>02</strong><span>Review</span><i>→</i><strong className="muted-step">03</strong><span className="muted-step">Deploy</span></div>
          </section>

          <div className="section-title-row">
            <div><h2>All projects <span className="count">{projects.length}</span></h2><p>Your projects and latest analysis</p></div>
            <button className="refresh-button" onClick={() => void refreshProjects()} aria-label="Refresh projects">↻</button>
          </div>

          {error && <div className="error-banner" role="alert">{error}</div>}
          {!cloudflareStatus.configured && <div className="deployment-notice" title={cloudflareStatus.message}>{cloudflareStatus.message}</div>}
          <div className="ai-toolbar">
            <label htmlFor="ai-provider">AI provider</label>
            <select id="ai-provider" value={aiProvider} onChange={(event) => setAIProvider(event.target.value as AIProvider)}>
              <option value="ollama">Ollama · local</option>
              <option value="groq" disabled={!aiStatus.groq.configured}>Groq · hosted{aiStatus.groq.configured ? "" : " (add API key)"}</option>
            </select>
            <span>{aiProvider === "groq"
              ? "Groq receives framework/build metadata and classified error categories, not source code or raw logs."
              : "Ollama runs locally; sanitized build logs stay on this computer."}</span>
          </div>

          <div className="project-grid">
            <form className="new-project-card" onSubmit={createProject}>
              <div className="new-card-icon">＋</div>
              <h3>Create a project</h3>
              <p>Name a project, then upload a ZIP or import a public GitHub repository.</p>
              <label htmlFor="project-name">Project name</label>
              <input id="project-name" value={name} onChange={(event) => setName(event.target.value)} placeholder="e.g. My portfolio" maxLength={80} required />
              <label htmlFor="project-zip">Source ZIP <span className="optional">OPTIONAL</span></label>
              <input id="project-zip" type="file" accept=".zip,application/zip" onChange={chooseFile} />
              {file && <div className="file-selected">↳ {file.name}</div>}
              <label htmlFor="github-repository">Public GitHub repository <span className="optional">OPTIONAL</span></label>
              <input
                id="github-repository"
                type="url"
                value={githubRepository}
                onChange={(event) => setGitHubRepository(event.target.value)}
                placeholder="https://github.com/owner/repository"
                maxLength={300}
              />
              <label htmlFor="github-branch">Branch <span className="optional">OPTIONAL · DEFAULT BRANCH IF BLANK</span></label>
              <input
                id="github-branch"
                value={githubBranch}
                onChange={(event) => setGitHubBranch(event.target.value)}
                placeholder="main"
                maxLength={200}
              />
              <button className="primary-button" disabled={busy}>{busy ? "Creating…" : githubRepository.trim() ? "Import & analyze" : file ? "Create & analyze" : "Create project"} <span>→</span></button>
              <div className="upload-hint">Choose one source · Public repositories only · Max archive 20 MB · Build starts only when you click Build</div>
            </form>

            {projects.map((project) => (
              <article className="project-card" key={project.id}>
                <div className="project-card-top">
                  <div className="project-icon">{project.name.charAt(0).toUpperCase()}</div>
                  <span className={project.analysis?.supported ? "tag tag-ready" : project.analysis ? "tag tag-review" : "tag tag-draft"}>
                    {project.analysis ? (project.analysis.supported ? "Ready to review" : "Unsupported") : "No source"}
                  </span>
                </div>
                <h3>{project.name}</h3>
                <div className="project-meta">{project.source_filename ?? "No ZIP uploaded"}<span>·</span>{new Date(project.created_at).toLocaleDateString()}</div>
                {project.analysis && <div className="analysis-box">
                  <div className="analysis-heading"><span>DETECTED PROJECT</span><span>{Math.round(project.analysis.confidence * 100)}% match</span></div>
                  <strong>{prettyFramework(project.analysis.framework)}</strong>
                  <div className="config-list">
                    <div><span>Package manager</span><code>{project.analysis.package_manager ?? "—"}</code></div>
                    <div><span>Install</span><code>{project.analysis.install_command ?? "No install needed"}</code></div>
                    <div><span>Build</span><code>{project.analysis.build_command ?? "Static files"}</code></div>
                    <div><span>Output</span><code>{project.analysis.output_directory}</code></div>
                    {project.analysis.source_directory && <div><span>Source folder</span><code>{project.analysis.source_directory}</code></div>}
                  </div>
                  {project.analysis.warnings.length > 0 && <div className="warning-note">ⓘ {project.analysis.warnings[0]}</div>}
                </div>}
                {project.analysis && <div className="ai-actions">
                  <button
                    className="secondary-button"
                    disabled={aiBusy !== null || !aiStatus[aiProvider].configured}
                    onClick={() => void requestAI(`project-${project.id}`, `/api/v1/projects/${project.id}/ai/summary`, "summary")}
                  >
                    {aiBusy === `project-${project.id}` ? "Thinking…" : "AI project summary"}
                  </button>
                  {aiResults[`project-${project.id}`] && <div className="ai-result">{aiResults[`project-${project.id}`]}</div>}
                  {aiErrors[`project-${project.id}`] && <div className="ai-error" role="alert">{aiErrors[`project-${project.id}`]}</div>}
                </div>}
                {project.analysis?.supported && project.build_config && <BuildSettings
                  key={`${project.id}-${project.build_config.updated_at ?? ""}`}
                  project={project}
                  building={buildingProject === project.id}
                  onSave={(config) => saveBuildConfig(project.id, config)}
                  onBuild={() => void startBuild(project.id)}
                />}
                {project.builds.length > 0 && <div className="build-history">
                  <div className="build-history-title">BUILD HISTORY</div>
                  {project.builds.map((build) => (
                  <section className="build-entry" key={build.id}>
                    <div className="build-entry-heading">
                      <span className={`tag ${build.status === "succeeded" ? "tag-ready" : build.status === "failed" ? "tag-failed" : build.status === "cancelled" ? "tag-draft" : "tag-review"}`}>{build.cancel_requested ? "cancelling" : build.status}{build.current_stage ? ` · ${build.current_stage.replaceAll("_", " ")}` : ""}</span>
                      {build.status === "running" && !build.cancel_requested && <button className="text-button" onClick={() => void cancelBuild(build.id)}>Cancel</button>}
                      {build.artifact_available && build.artifact_url && <button
                        className="text-button"
                        onClick={() => void downloadArtifact(build.id, build.artifact_url!)}
                        disabled={downloadingBuild === build.id}
                      >
                        {downloadingBuild === build.id ? "Preparing download…" : "Download artifact"}
                      </button>}
                    </div>
                    {build.error && <div className="build-error">{build.error}</div>}
                    {build.status === "failed" && <div className="ai-actions">
                      <button
                        className="secondary-button"
                        disabled={aiBusy !== null || !aiStatus[aiProvider].configured}
                        onClick={() => void requestAI(`build-${build.id}`, `/api/v1/builds/${build.id}/ai/diagnosis`, "diagnosis")}
                      >
                        {aiBusy === `build-${build.id}` ? "Analyzing…" : "AI failure diagnosis"}
                      </button>
                      {aiResults[`build-${build.id}`] && <div className="ai-result">{aiResults[`build-${build.id}`]}</div>}
                      {aiErrors[`build-${build.id}`] && <div className="ai-error" role="alert">{aiErrors[`build-${build.id}`]}</div>}
                    </div>}
                    {build.status === "succeeded" && build.artifact_available && cloudflareStatus.configured && <CloudflareDeployForm
                      buildId={build.id}
                      busy={deployingBuild === build.id}
                      disabled={build.deployments.some((deployment) => ["queued", "running"].includes(deployment.status))}
                      onDeploy={(projectName, environment) =>
                        void startDeployment(build.id, projectName, environment)
                      }
                    />}
                    {build.deployments.length > 0 && <div className="deployment-history">
                      {build.deployments.map((deployment) => (
                        <div className="deployment-entry" key={deployment.id}>
                          <div className="deployment-entry-heading">
                            <span className={`tag ${deployment.status === "succeeded" ? "tag-ready" : deployment.status === "failed" ? "tag-failed" : "tag-review"}`}>
                              {deployment.status} · {deployment.branch === "production" ? "production" : "preview"} · {deployment.project_name}
                            </span>
                            {deployment.deployment_url && <a className="text-button" href={deployment.deployment_url} target="_blank" rel="noreferrer">
                              {deployment.branch === "production" ? "Open live site" : "Open preview"}
                            </a>}
                          </div>
                          {deployment.error && <div className="build-error">{deployment.error}</div>}
                          {deployment.log && <details className="deployment-log">
                            <summary>Deployment log · {deployment.branch}</summary>
                            <pre>{deployment.log}</pre>
                          </details>}
                        </div>
                      ))}
                    </div>}
                    {build.stages.length > 0 && <details className="stage-details">
                      <summary>{build.stages.length} pipeline stages · {build.id.slice(0, 8)}</summary>
                      <div className="stage-list">
                        {build.stages.map((stage) => <details className="stage-item" key={stage.name}>
                          <summary><span>{stage.name.replaceAll("_", " ")}</span><span className={`stage-status stage-${stage.status}`}>{stage.status}</span></summary>
                          {stage.error && <p className="build-error">{stage.error}</p>}
                          {stage.log && <pre>{stage.log}</pre>}
                        </details>)}
                      </div>
                    </details>}
                  </section>
                  ))}
                </div>}
                <div className="card-footer"><span>Project ID <code>{project.id.slice(0, 8)}</code></span><span>{project.builds.some((build) => build.deployments.length > 0) ? "Cloudflare Pages" : "Local build"}</span></div>
              </article>
            ))}
          </div>

          {projects.length === 0 && !error && <div className="empty-note">Your projects will appear here after you create one.</div>}

          <footer className="safety-note"><span>♢</span><p><strong>Build safety still matters.</strong> Build scripts run in disposable Docker containers with resource limits and no host credentials. Cloudflare and Groq credentials stay in the API environment and are never sent to the browser or build container. Builds require outbound network access. Authentication and project ownership do not make public builds safe; stronger worker isolation, resource and egress controls, abuse limits, and a security review are still required before public multi-user use.</p></footer>
        </div>
      </section>
    </main>
  );
}

function CloudflareDeployForm({
  buildId,
  busy,
  disabled,
  onDeploy,
}: {
  buildId: string;
  busy: boolean;
  disabled: boolean;
  onDeploy: (projectName: string, environment: DeploymentEnvironment) => void;
}) {
  const [projectName, setProjectName] = useState("");
  const [environment, setEnvironment] = useState<DeploymentEnvironment>("production");
  const fieldId = useId();

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    onDeploy(projectName, environment);
  }

  return (
    <form className="deploy-form" onSubmit={submit}>
      <label htmlFor={`cloudflare-pages-project-${fieldId}-${buildId}`}>Cloudflare Pages site name</label>
      <div className="deploy-form-row">
        <input
          id={`cloudflare-pages-project-${fieldId}-${buildId}`}
          value={projectName}
          onChange={(event) => setProjectName(event.target.value)}
          placeholder="e.g. my-site"
          pattern="[a-z0-9]([a-z0-9-]{0,56}[a-z0-9])?"
          maxLength={58}
          required
        />
        <select
          aria-label="Deployment environment"
          value={environment}
          onChange={(event) =>
            setEnvironment(event.target.value === "preview" ? "preview" : "production")
          }
          disabled={busy || disabled}
        >
          <option value="production">Production</option>
          <option value="preview">Preview</option>
        </select>
        <button className="secondary-button" type="submit" disabled={busy || disabled}>
          {busy ? "Queuing…" : disabled ? "Deployment running…" : environment === "production" ? "Deploy website" : "Deploy preview"}
        </button>
      </div>
      <div className="upload-hint">
        {environment === "production"
          ? "Creates the Pages project if needed and publishes its production URL."
          : "Publishes a preview to the deployai-preview branch of an existing Pages project."}
      </div>
    </form>
  );
}

async function responseMessage(response: Response) {
  const payload = await response.json().catch(() => null);
  return typeof payload?.detail === "string" ? payload.detail : `Request failed (${response.status}).`;
}

function BuildSettings({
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
  const [installCommand, setInstallCommand] = useState(initial.install_command ?? "");
  const [buildScript, setBuildScript] = useState(initial.build_script ?? "");
  const [testScript, setTestScript] = useState(initial.test_script ?? "");
  const [outputDirectory, setOutputDirectory] = useState(initial.output_directory);
  const [saved, setSaved] = useState(true);
  const [savingNow, setSavingNow] = useState(false);
  const [saveError, setSaveError] = useState("");

  const installCommands: Record<string, string[]> = {
    npm: ["npm ci", "npm install"],
    pnpm: ["pnpm install --frozen-lockfile", "pnpm install"],
    yarn: ["yarn install --frozen-lockfile", "yarn install"],
  };
  const packageManager = project.analysis?.package_manager;

  function markChanged(update: () => void) {
    update();
    setSaved(false);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSavingNow(true);
    setSaveError("");
    try {
      await onSave({
        install_command: installCommand || null,
        build_script: buildScript || null,
        test_script: testScript || null,
        output_directory: outputDirectory,
      });
      setSaved(true);
    } catch (reason) {
      setSaveError(reason instanceof Error ? reason.message : "Could not save this build plan.");
    } finally {
      setSavingNow(false);
    }
  }

  return (
    <div className="build-settings">
      <div className="build-settings-title">REVIEW BUILD PLAN</div>
      <form onSubmit={submit}>
        {packageManager && <label>Install command
          <select value={installCommand} onChange={(event) => markChanged(() => setInstallCommand(event.target.value))}>
            {(installCommands[packageManager] ?? []).map((command) => <option key={command} value={command}>{command}</option>)}
          </select>
        </label>}
        {scripts.length > 0 && <label>Build script
          <select value={buildScript} required={project.analysis?.framework !== "static-html"} onChange={(event) => markChanged(() => setBuildScript(event.target.value))}>
            <option value="">Select a script</option>
            {scripts.map((script) => <option key={script} value={script}>{script}</option>)}
          </select>
        </label>}
        {scripts.length > 0 && <label>Test script <span className="optional">OPTIONAL</span>
          <select value={testScript} onChange={(event) => markChanged(() => setTestScript(event.target.value))}>
            <option value="">Skip tests</option>
            {scripts.map((script) => <option key={script} value={script}>{script}</option>)}
          </select>
        </label>}
        <label>Output directory
          <input value={outputDirectory} onChange={(event) => markChanged(() => setOutputDirectory(event.target.value))} required maxLength={180} />
        </label>
        {saveError && <div className="build-error" role="alert">{saveError}</div>}
        <div className="build-actions">
          <button className="secondary-button" type="submit" disabled={savingNow || saved}>{savingNow ? "Saving…" : "Save plan"}</button>
          <button className="primary-button" type="button" disabled={!saved || savingNow || building} onClick={onBuild}>{building ? "Queuing…" : "Build project"} <span>→</span></button>
        </div>
      </form>
      <div className="upload-hint">Only detected scripts and safe relative output paths are accepted.</div>
    </div>
  );
}
