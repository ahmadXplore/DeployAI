"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { BuildsView } from "@/components/BuildsView";
import { CreateProjectDrawer } from "@/components/CreateProjectDrawer";
import { DeploymentsView } from "@/components/DeploymentsView";
import { ProjectCard } from "@/components/ProjectCard";
import { ProjectWorkbench } from "@/components/ProjectWorkbench";
import { Sidebar } from "@/components/Sidebar";
import {
  SystemPromptModal,
  type SystemPromptData,
} from "@/components/SystemPromptModal";
import { SystemStatusView } from "@/components/SystemStatusView";
import { ToastViewport, type ToastItem, type ToastTone } from "@/components/ToastViewport";
import { Topbar } from "@/components/Topbar";
import { API_URL, apiFetch, createIdempotencyKey, readErrorDetail } from "@/lib/api";
import { authClient } from "@/lib/auth/client";
import type {
  AIProvider,
  AIStatus,
  AuditEvent,
  BuildConfig,
  BuildConfigSuggestion,
  CloudflareStatus,
  DeploymentEnvironment,
  EnvVarScope,
  Project,
  ProviderConnection,
  WebhookActivationResult,
  WorkerStatus,
  WorkspaceView,
} from "@/types/deployai";

const managedAuthEnabled = process.env.NEXT_PUBLIC_DEPLOYAI_AUTH_MODE === "neon";

const IDLE_TIMEOUT_MS = 20 * 60 * 1000;
const IDLE_WARNING_MS = 60 * 1000;
const LAST_ACTIVITY_KEY = "deployai:lastActivity";
const LOGOUT_EVENT_KEY = "deployai:logoutEvent";

export default function Home() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [auditEvents, setAuditEvents] = useState<AuditEvent[]>([]);
  const [providerConnections, setProviderConnections] = useState<ProviderConnection[]>([]);
  const [activeView, setActiveView] = useState<WorkspaceView>("projects");
  const [selectedProjectId, setSelectedProjectId] = useState<string | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<"all" | "ready" | "failed" | "empty">("all");

  const [authReady, setAuthReady] = useState(!managedAuthEnabled);
  const [idleRemainingSec, setIdleRemainingSec] = useState<number | null>(null);

  const [error, setError] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const [apiConnected, setApiConnected] = useState(false);
  const [workerStatus, setWorkerStatus] = useState<WorkerStatus>({
    state: "offline",
    message: "Start the build worker.",
  });
  const [cloudflareStatus, setCloudflareStatus] = useState<CloudflareStatus>({
    configured: false,
    message: "Cloudflare is not configured.",
  });
  const [aiStatus, setAIStatus] = useState<AIStatus>({
    ollama: { configured: true, model: "llama3.2" },
    groq: { configured: false, model: "openai/gpt-oss-120b" },
  });
  const [aiProvider, setAIProvider] = useState<AIProvider>("ollama");
  const [aiBusyKey, setAIBusyKey] = useState<string | null>(null);
  const [aiResults, setAIResults] = useState<Record<string, string>>({});
  const [aiErrors, setAIErrors] = useState<Record<string, string>>({});
  const [aiSuggestions, setAISuggestions] = useState<Record<string, BuildConfigSuggestion>>({});

  const [buildingProject, setBuildingProject] = useState<string | null>(null);
  const [deployingBuild, setDeployingBuild] = useState<string | null>(null);
  const [rollingBackId, setRollingBackId] = useState<string | null>(null);
  const [downloadingBuild, setDownloadingBuild] = useState<string | null>(null);

  const [userEmail, setUserEmail] = useState("");
  const [signingOut, setSigningOut] = useState(false);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [promptModal, setPromptModal] = useState<SystemPromptData | null>(null);

  const lastActivityRef = useRef<number>(Date.now());
  const loggingOutRef = useRef<boolean>(false);
  const toastTimersRef = useRef<Record<string, number>>({});
  const prevBuildStatusesRef = useRef<Record<string, string>>({});
  const prevDeploymentStatusesRef = useRef<Record<string, string>>({});
  const statusBaselineReadyRef = useRef<boolean>(false);
  const apiErrorToastShownRef = useRef<boolean>(false);

  const dismissToast = useCallback((id: string) => {
    const timer = toastTimersRef.current[id];
    if (timer !== undefined) {
      window.clearTimeout(timer);
      delete toastTimersRef.current[id];
    }
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const notifyToast = useCallback(
    (
      tone: ToastTone,
      title: string,
      message: string,
      options?: {
        actionLabel?: string;
        actionHref?: string;
        onAction?: () => void;
        durationMs?: number;
      },
    ) => {
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const item: ToastItem = {
        id,
        tone,
        title,
        message,
        actionLabel: options?.actionLabel,
        actionHref: options?.actionHref,
        onAction: options?.onAction,
      };
      setToasts((prev) => [...prev.slice(-4), item]);
      const duration = options?.durationMs ?? (tone === "error" ? 9000 : 5500);
      toastTimersRef.current[id] = window.setTimeout(() => {
        dismissToast(id);
      }, duration);
    },
    [dismissToast],
  );

  useEffect(() => {
    return () => {
      for (const timer of Object.values(toastTimersRef.current)) {
        window.clearTimeout(timer);
      }
      toastTimersRef.current = {};
    };
  }, []);

  const wipeSensitiveWorkspaceState = useCallback(() => {
    setProjects([]);
    setAuditEvents([]);
    setProviderConnections([]);
    setSelectedProjectId(null);
    setDrawerOpen(false);
    setAIResults({});
    setAIErrors({});
    setAISuggestions({});
    setAIBusyKey(null);
    setUserEmail("");
    setIdleRemainingSec(null);
    setError("");
    for (const timer of Object.values(toastTimersRef.current)) {
      window.clearTimeout(timer);
    }
    toastTimersRef.current = {};
    setToasts([]);
    setPromptModal(null);
    prevBuildStatusesRef.current = {};
    prevDeploymentStatusesRef.current = {};
    statusBaselineReadyRef.current = false;
  }, []);

  const performLogout = useCallback(async () => {
    if (!managedAuthEnabled || loggingOutRef.current) return;
    loggingOutRef.current = true;
    setSigningOut(true);
    wipeSensitiveWorkspaceState();

    try {
      window.localStorage.removeItem(LAST_ACTIVITY_KEY);
      window.localStorage.setItem(LOGOUT_EVENT_KEY, String(Date.now()));
    } catch {
      // Ignore storage errors in restricted browser contexts.
    }

    try {
      await authClient.signOut();
    } catch {
      // State is already cleared locally even if network sign-out fails.
    } finally {
      window.location.replace("/auth");
    }
  }, [wipeSensitiveWorkspaceState]);

  const refreshProjects = useCallback(
    async (manual = false) => {
      if (manual) setRefreshing(true);
      try {
        const response = await apiFetch(`${API_URL}/api/v1/projects`, {
          cache: "no-store",
        });
        if (response.status === 401 && managedAuthEnabled) {
          await performLogout();
          return;
        }
        if (!response.ok) {
          throw new Error(`Could not load projects (${response.status}).`);
        }
        const loaded: Project[] = await response.json();

        const nextBuilds: Record<string, string> = {};
        const nextDeployments: Record<string, string> = {};
        const wasReady = statusBaselineReadyRef.current;

        for (const project of loaded) {
          for (const build of project.builds) {
            nextBuilds[build.id] = build.status;
            const prevStatus = prevBuildStatusesRef.current[build.id];
            if (wasReady && prevStatus && ["queued", "running"].includes(prevStatus)) {
              if (build.status === "succeeded") {
                setPromptModal({
                  tone: "success",
                  badge: "Done",
                  title: "Build succeeded",
                  message: `${project.name} (#${build.id.slice(0, 8)}) finished and generated a deployable artifact.`,
                  actionLabel: "Inspect project",
                  onAction: () => {
                    setActiveView("projects");
                    setSelectedProjectId(project.id);
                  },
                });
              } else if (build.status === "failed") {
                setPromptModal({
                  tone: "error",
                  badge: "Error",
                  title: "Build failed",
                  message:
                    build.error || `${project.name} build #${build.id.slice(0, 8)} failed.`,
                  actionLabel: "Inspect logs",
                  onAction: () => {
                    setActiveView("projects");
                    setSelectedProjectId(project.id);
                  },
                });
              } else if (build.status === "cancelled") {
                notifyToast(
                  "info",
                  "Build cancelled",
                  `${project.name} build #${build.id.slice(0, 8)} was cancelled.`,
                );
              }
            }

            for (const deployment of build.deployments) {
              nextDeployments[deployment.id] = deployment.status;
              const prevDepStatus = prevDeploymentStatusesRef.current[deployment.id];
              if (
                wasReady &&
                prevDepStatus &&
                ["queued", "running"].includes(prevDepStatus)
              ) {
                if (deployment.status === "succeeded") {
                  const healthNote =
                    deployment.verification_status === "verified"
                      ? ` Verified live (HTTP ${deployment.http_status ?? 200}).`
                      : deployment.verification_status === "failed"
                      ? " Warning: post-deploy health check failed."
                      : "";
                  setPromptModal({
                    tone: deployment.verification_status === "failed" ? "warning" : "success",
                    badge:
                      deployment.verification_status === "failed" ? "Warning" : "Done",
                    title: deployment.rollback_from_deployment_id
                      ? "Rollback completed"
                      : "Deployment live",
                    message: `${deployment.project_name} (${deployment.branch}) published.${healthNote}`,
                    actionLabel: deployment.deployment_url ? "Open site ↗" : undefined,
                    actionHref: deployment.deployment_url ?? undefined,
                  });
                } else if (deployment.status === "failed") {
                  setPromptModal({
                    tone: "error",
                    badge: "Error",
                    title: deployment.rollback_from_deployment_id
                      ? "Rollback failed"
                      : "Deployment failed",
                    message:
                      deployment.error ||
                      `${deployment.project_name} (${deployment.branch}) deployment failed.`,
                  });
                }
              }
            }
          }
        }

        prevBuildStatusesRef.current = nextBuilds;
        prevDeploymentStatusesRef.current = nextDeployments;
        statusBaselineReadyRef.current = true;
        apiErrorToastShownRef.current = false;

        setProjects(loaded);
        setApiConnected(true);

        const auditResponse = await apiFetch(`${API_URL}/api/v1/audit-events`, {
          cache: "no-store",
        });
        if (auditResponse.ok) {
          setAuditEvents(await auditResponse.json());
        }

        const healthResponse = await fetch(`${API_URL}/health`, { cache: "no-store" });
        let fallbackCloudflare: CloudflareStatus = {
          configured: false,
          message: "Cloudflare status is unavailable.",
        };
        if (healthResponse.ok) {
          const health = await healthResponse.json();
          setWorkerStatus(
            health.worker ?? { state: "offline", message: "Worker status is unavailable." },
          );
          fallbackCloudflare = health.cloudflare ?? fallbackCloudflare;
          setAIStatus(
            health.ai ?? {
              ollama: { configured: true, model: "llama3.2" },
              groq: { configured: false, model: "openai/gpt-oss-120b" },
            },
          );
        }

        const providerResponse = await apiFetch(`${API_URL}/api/v1/provider-connections`, {
          cache: "no-store",
        });
        if (providerResponse.ok) {
          const providerPayload = await providerResponse.json();
          setProviderConnections(providerPayload.connections ?? []);
          setCloudflareStatus(providerPayload.effective_cloudflare ?? fallbackCloudflare);
        } else {
          setCloudflareStatus(fallbackCloudflare);
        }
        setError("");
        if (manual) {
          notifyToast(
            "info",
            "Workspace synced",
            `Loaded ${loaded.length} project${loaded.length === 1 ? "" : "s"}.`,
            { durationMs: 3200 },
          );
        }
      } catch (reason) {
        const message =
          reason instanceof Error ? reason.message : "The DeployAI API is unavailable.";
        if (
          managedAuthEnabled &&
          message.toLowerCase().includes("session has expired")
        ) {
          await performLogout();
          return;
        }
        setApiConnected(false);
        setError(message);
        if (manual || !apiErrorToastShownRef.current) {
          apiErrorToastShownRef.current = true;
          setPromptModal({
            tone: "error",
            badge: "Error",
            title: "Workspace sync error",
            message,
          });
        }
      } finally {
        if (manual) setRefreshing(false);
      }
    },
    [notifyToast, performLogout],
  );

  // Verify session and enforce idle expiry before loading workspace data.
  useEffect(() => {
    if (!managedAuthEnabled) {
      void refreshProjects();
      return;
    }

    let active = true;
    void (async () => {
      try {
        const { data, error: sessionError } = await authClient.getSession();
        if (!active) return;

        if (sessionError || !data?.user) {
          await performLogout();
          return;
        }

        let storedActivity: number | null = null;
        try {
          const raw = window.localStorage.getItem(LAST_ACTIVITY_KEY);
          if (raw) {
            const parsed = Number(raw);
            if (Number.isFinite(parsed)) storedActivity = parsed;
          }
        } catch {
          storedActivity = null;
        }

        const now = Date.now();
        if (storedActivity !== null && now - storedActivity >= IDLE_TIMEOUT_MS) {
          await performLogout();
          return;
        }

        lastActivityRef.current = now;
        try {
          window.localStorage.setItem(LAST_ACTIVITY_KEY, String(now));
        } catch {
          // Ignore storage errors.
        }
        setUserEmail(data.user.email ?? "");
        setAuthReady(true);
      } catch {
        if (active) {
          await performLogout();
        }
      }
    })();

    return () => {
      active = false;
    };
  }, [performLogout, refreshProjects]);

  useEffect(() => {
    if (!authReady) return;
    if (managedAuthEnabled) {
      void refreshProjects();
    }
  }, [authReady, refreshProjects]);

  // 20-minute idle auto-logout + cross-tab session isolation.
  useEffect(() => {
    if (!managedAuthEnabled || !authReady) return;

    let lastStorageWrite = 0;

    function recordActivity() {
      const now = Date.now();
      lastActivityRef.current = now;
      setIdleRemainingSec(null);
      if (now - lastStorageWrite >= 5000) {
        lastStorageWrite = now;
        try {
          window.localStorage.setItem(LAST_ACTIVITY_KEY, String(now));
        } catch {
          // Ignore storage errors.
        }
      }
    }

    function checkIdleExpiry() {
      let latest = lastActivityRef.current;
      try {
        const stored = Number(window.localStorage.getItem(LAST_ACTIVITY_KEY));
        if (Number.isFinite(stored) && stored > latest) {
          latest = stored;
          lastActivityRef.current = stored;
        }
      } catch {
        // Ignore storage errors.
      }

      const elapsed = Date.now() - latest;
      if (elapsed >= IDLE_TIMEOUT_MS) {
        void performLogout();
        return;
      }

      const remaining = IDLE_TIMEOUT_MS - elapsed;
      if (remaining <= IDLE_WARNING_MS) {
        setIdleRemainingSec(Math.ceil(remaining / 1000));
      } else {
        setIdleRemainingSec(null);
      }
    }

    const activityEvents: (keyof WindowEventMap)[] = [
      "mousemove",
      "mousedown",
      "keydown",
      "scroll",
      "touchstart",
      "pointerdown",
      "click",
    ];
    for (const evt of activityEvents) {
      window.addEventListener(evt, recordActivity, { passive: true });
    }

    const onVisibilityOrFocus = () => {
      if (document.visibilityState === "visible") {
        checkIdleExpiry();
      }
    };
    document.addEventListener("visibilitychange", onVisibilityOrFocus);
    window.addEventListener("focus", onVisibilityOrFocus);

    const onStorage = (event: StorageEvent) => {
      if (event.key === LOGOUT_EVENT_KEY && event.newValue) {
        wipeSensitiveWorkspaceState();
        window.location.replace("/auth");
      } else if (event.key === LAST_ACTIVITY_KEY && event.newValue) {
        const ts = Number(event.newValue);
        if (Number.isFinite(ts) && ts > lastActivityRef.current) {
          lastActivityRef.current = ts;
          setIdleRemainingSec(null);
        }
      }
    };
    window.addEventListener("storage", onStorage);

    const timer = window.setInterval(checkIdleExpiry, 5000);

    return () => {
      for (const evt of activityEvents) {
        window.removeEventListener(evt, recordActivity);
      }
      document.removeEventListener("visibilitychange", onVisibilityOrFocus);
      window.removeEventListener("focus", onVisibilityOrFocus);
      window.removeEventListener("storage", onStorage);
      window.clearInterval(timer);
    };
  }, [authReady, performLogout, wipeSensitiveWorkspaceState]);

  useEffect(() => {
    if (!authReady) return;
    const hasLiveWork = projects.some((project) =>
      project.builds.some(
        (build) =>
          ["queued", "running"].includes(build.status) ||
          build.deployments.some((deployment) =>
            ["queued", "running"].includes(deployment.status),
          ),
      ),
    );
    if (!hasLiveWork) return;
    const timer = window.setInterval(() => void refreshProjects(), 2000);
    return () => window.clearInterval(timer);
  }, [authReady, projects, refreshProjects]);

  const selectedProject = useMemo(
    () => projects.find((project) => project.id === selectedProjectId) ?? null,
    [projects, selectedProjectId],
  );

  const metrics = useMemo(() => {
    const activeBuilds = projects.reduce(
      (sum, p) =>
        sum + p.builds.filter((b) => ["queued", "running"].includes(b.status)).length,
      0,
    );
    const totalDeployments = projects.reduce(
      (sum, p) => sum + p.builds.reduce((dSum, b) => dSum + b.deployments.length, 0),
      0,
    );
    const liveSites = projects.filter((p) =>
      p.builds.some((b) =>
        b.deployments.some((d) => d.status === "succeeded" && d.deployment_url),
      ),
    ).length;
    const passedBuilds = projects.filter((p) => p.builds[0]?.status === "succeeded").length;
    return { activeBuilds, totalDeployments, liveSites, passedBuilds };
  }, [projects]);

  const filteredProjects = useMemo(() => {
    const query = searchQuery.trim().toLowerCase();
    return projects.filter((project) => {
      if (query) {
        const matchesName = project.name.toLowerCase().includes(query);
        const matchesFramework = (project.analysis?.framework ?? "")
          .toLowerCase()
          .includes(query);
        const matchesFile = (project.source_filename ?? "").toLowerCase().includes(query);
        if (!matchesName && !matchesFramework && !matchesFile) return false;
      }

      if (statusFilter === "ready") {
        return Boolean(project.analysis?.supported);
      }
      if (statusFilter === "failed") {
        return project.builds[0]?.status === "failed";
      }
      if (statusFilter === "empty") {
        return !project.analysis;
      }
      return true;
    });
  }, [projects, searchQuery, statusFilter]);

  async function withActionFeedback<T>(
    errorTitle: string,
    fn: () => Promise<T>,
  ): Promise<T> {
    try {
      return await fn();
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : errorTitle;
      setPromptModal({
        tone: "error",
        badge: "Error",
        title: errorTitle,
        message,
      });
      throw reason;
    }
  }

  async function createZipProject(name: string, file: File | null) {
    await withActionFeedback("Could not create project", async () => {
      const createResponse = await apiFetch(`${API_URL}/api/v1/projects`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      if (!createResponse.ok) throw new Error(await readErrorDetail(createResponse));
      const created: Project = await createResponse.json();
      if (file) {
        const uploadResponse = await apiFetch(
          `${API_URL}/api/v1/projects/${created.id}/source?filename=${encodeURIComponent(file.name)}`,
          { method: "PUT", headers: { "Content-Type": "application/zip" }, body: file },
        );
        if (!uploadResponse.ok) throw new Error(await readErrorDetail(uploadResponse));
      }
      setActiveView("projects");
      setSelectedProjectId(created.id);
      setPromptModal({
        tone: "success",
        badge: "Done",
        title: "Project created",
        message: file
          ? `"${name}" created and analyzed from ${file.name}.`
          : `"${name}" created in your workspace.`,
      });
      await refreshProjects();
    });
  }

  async function importGitHubProject(
    name: string,
    repositoryUrl: string,
    branch: string,
  ) {
    await withActionFeedback("GitHub import failed", async () => {
      const importResponse = await apiFetch(`${API_URL}/api/v1/projects/github`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name,
          repository_url: repositoryUrl,
          branch: branch || null,
        }),
      });
      if (!importResponse.ok) throw new Error(await readErrorDetail(importResponse));
      const created: Project = await importResponse.json();
      setActiveView("projects");
      setSelectedProjectId(created.id);
      setPromptModal({
        tone: "success",
        badge: "Done",
        title: "GitHub repository imported",
        message: `"${name}" cloned and analyzed.`,
      });
      await refreshProjects();
    });
  }

  async function uploadSource(projectId: string, file: File) {
    await withActionFeedback("Source upload failed", async () => {
      const response = await apiFetch(
        `${API_URL}/api/v1/projects/${projectId}/source?filename=${encodeURIComponent(file.name)}`,
        { method: "PUT", headers: { "Content-Type": "application/zip" }, body: file },
      );
      if (!response.ok) throw new Error(await readErrorDetail(response));
      setPromptModal({
        tone: "success",
        badge: "Done",
        title: "Source archive updated",
        message: `"${file.name}" uploaded and re-analyzed.`,
      });
      await refreshProjects();
    });
  }

  async function saveBuildConfig(projectId: string, config: BuildConfig) {
    await withActionFeedback("Could not save build plan", async () => {
      const response = await apiFetch(`${API_URL}/api/v1/projects/${projectId}/build-config`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(config),
      });
      if (!response.ok) throw new Error(await readErrorDetail(response));
      setPromptModal({
        tone: "success",
        badge: "Done",
        title: "Build plan saved",
        message: "Allowlisted commands and output directory updated.",
      });
      await refreshProjects();
    });
  }

  async function startBuild(projectId: string) {
    setBuildingProject(projectId);
    setError("");
    try {
      const response = await apiFetch(`${API_URL}/api/v1/projects/${projectId}/builds`, {
        method: "POST",
        headers: { "Idempotency-Key": createIdempotencyKey() },
      });
      if (!response.ok) throw new Error(await readErrorDetail(response));
      notifyToast(
        "info",
        "Build queued",
        "Isolated 6-stage container build started.",
      );
      await refreshProjects();
    } catch (reason) {
      const message =
        reason instanceof Error ? reason.message : "Could not queue the build.";
      setError(message);
      setPromptModal({
        tone: "error",
        badge: "Error",
        title: "Could not start build",
        message,
      });
    } finally {
      setBuildingProject(null);
    }
  }

  async function cancelBuild(buildId: string) {
    try {
      const response = await apiFetch(`${API_URL}/api/v1/builds/${buildId}/cancel`, {
        method: "POST",
      });
      if (!response.ok) throw new Error(await readErrorDetail(response));
      notifyToast(
        "info",
        "Cancellation requested",
        `Stopping build #${buildId.slice(0, 8)}…`,
      );
      await refreshProjects();
    } catch (reason) {
      const message =
        reason instanceof Error ? reason.message : "Could not cancel the build.";
      setError(message);
      setPromptModal({
        tone: "error",
        badge: "Error",
        title: "Could not cancel build",
        message,
      });
    }
  }

  async function downloadArtifact(buildId: string, artifactUrl: string) {
    setDownloadingBuild(buildId);
    setError("");
    try {
      const response = await apiFetch(`${API_URL}${artifactUrl}`);
      if (!response.ok) throw new Error(await readErrorDetail(response));
      const objectUrl = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = objectUrl;
      link.download = `deployai-build-${buildId}.zip`;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
      setPromptModal({
        tone: "success",
        badge: "Done",
        title: "Artifact downloaded",
        message: `Saved deployai-build-${buildId.slice(0, 8)}.zip.`,
      });
    } catch (reason) {
      const message =
        reason instanceof Error ? reason.message : "Could not download the build artifact.";
      setError(message);
      setPromptModal({
        tone: "error",
        badge: "Error",
        title: "Download failed",
        message,
      });
    } finally {
      setDownloadingBuild(null);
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
        headers: {
          "Content-Type": "application/json",
          "Idempotency-Key": createIdempotencyKey(),
        },
        body: JSON.stringify({ project_name: projectName, environment }),
      });
      if (!response.ok) throw new Error(await readErrorDetail(response));
      notifyToast(
        "info",
        "Deployment queued",
        `Publishing ${projectName} (${environment}) to Cloudflare Pages…`,
      );
      await refreshProjects();
    } catch (reason) {
      const message =
        reason instanceof Error
          ? reason.message
          : "Could not queue the Cloudflare deployment.";
      setError(message);
      setPromptModal({
        tone: "error",
        badge: "Error",
        title: "Could not queue deployment",
        message,
      });
    } finally {
      setDeployingBuild(null);
    }
  }

  async function rollbackDeployment(deploymentId: string) {
    setRollingBackId(deploymentId);
    setError("");
    try {
      const response = await apiFetch(`${API_URL}/api/v1/deployments/${deploymentId}/rollback`, {
        method: "POST",
        headers: { "Idempotency-Key": createIdempotencyKey() },
      });
      if (!response.ok) throw new Error(await readErrorDetail(response));
      notifyToast(
        "info",
        "Rollback queued",
        `Restoring deployment #${deploymentId.slice(0, 8)} to live production…`,
      );
      await refreshProjects();
    } catch (reason) {
      const message =
        reason instanceof Error ? reason.message : "Could not queue deployment rollback.";
      setError(message);
      setPromptModal({
        tone: "error",
        badge: "Error",
        title: "Rollback failed",
        message,
      });
    } finally {
      setRollingBackId(null);
    }
  }

  async function deleteLiveSite(projectId: string, pagesProjectName: string) {
    await withActionFeedback("Live site deletion failed", async () => {
      const response = await apiFetch(
        `${API_URL}/api/v1/projects/${projectId}/sites/${encodeURIComponent(pagesProjectName)}`,
        { method: "DELETE" },
      );
      if (!response.ok) throw new Error(await readErrorDetail(response));
      setPromptModal({
        tone: "success",
        badge: "Deleted",
        title: "Live site deleted",
        message: `https://${pagesProjectName}.pages.dev has been deleted from Cloudflare Pages.`,
      });
      await refreshProjects();
    });
  }

  async function addDomain(
    projectId: string,
    pagesProjectName: string,
    hostname: string,
  ) {
    await withActionFeedback("Could not add custom domain", async () => {
      const response = await apiFetch(`${API_URL}/api/v1/projects/${projectId}/domains`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pages_project_name: pagesProjectName, hostname }),
      });
      if (!response.ok) throw new Error(await readErrorDetail(response));
      setPromptModal({
        tone: "success",
        badge: "Done",
        title: "Custom domain registered",
        message: `Added ${hostname}. Configure the CNAME/TXT records shown on the page, then click Verify DNS.`,
      });
      await refreshProjects();
    });
  }

  async function verifyDomain(projectId: string, domainId: string) {
    await withActionFeedback("Domain verification failed", async () => {
      const response = await apiFetch(
        `${API_URL}/api/v1/projects/${projectId}/domains/${domainId}/verify`,
        { method: "POST" },
      );
      if (!response.ok) throw new Error(await readErrorDetail(response));
      const updated = await response.json();
      if (updated.verification_status === "active") {
        setPromptModal({
          tone: "success",
          badge: "Done",
          title: "Custom domain active",
          message: `${updated.hostname} is verified and active with SSL (${updated.ssl_status}).`,
        });
      } else if (updated.verification_status === "failed") {
        setPromptModal({
          tone: "error",
          badge: "Error",
          title: "Domain verification failed",
          message:
            updated.verification_error || `${updated.hostname} failed DNS verification.`,
        });
      } else {
        notifyToast(
          "info",
          "DNS status refreshed",
          `${updated.hostname}: ${updated.verification_status} (SSL: ${updated.ssl_status}).`,
        );
      }
      await refreshProjects();
    });
  }

  async function deleteDomain(projectId: string, domainId: string) {
    const project = projects.find((item) => item.id === projectId);
    const domain = project?.domains?.find((item) => item.id === domainId);
    await withActionFeedback("Domain removal failed", async () => {
      const response = await apiFetch(
        `${API_URL}/api/v1/projects/${projectId}/domains/${domainId}`,
        { method: "DELETE" },
      );
      if (!response.ok) throw new Error(await readErrorDetail(response));
      setPromptModal({
        tone: "success",
        badge: "Deleted",
        title: "Custom domain removed",
        message: `"${domain?.hostname ?? "Custom domain"}" has been detached from Cloudflare Pages.`,
      });
      await refreshProjects();
    });
  }

  async function saveEnvVar(
    projectId: string,
    key: string,
    value: string,
    environment: EnvVarScope,
  ) {
    await withActionFeedback("Could not save environment variable", async () => {
      const response = await apiFetch(`${API_URL}/api/v1/projects/${projectId}/env-vars`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key, value, environment }),
      });
      if (!response.ok) throw new Error(await readErrorDetail(response));
      setPromptModal({
        tone: "success",
        badge: "Done",
        title: "Environment variable saved",
        message: `${key} (${environment}) encrypted and stored for builds.`,
      });
      await refreshProjects();
    });
  }

  async function deleteEnvVar(projectId: string, envId: string) {
    const project = projects.find((item) => item.id === projectId);
    const existing = project?.env_vars?.find((item) => item.id === envId);
    await withActionFeedback("Could not remove environment variable", async () => {
      const response = await apiFetch(
        `${API_URL}/api/v1/projects/${projectId}/env-vars/${envId}`,
        { method: "DELETE" },
      );
      if (!response.ok) throw new Error(await readErrorDetail(response));
      setPromptModal({
        tone: "success",
        badge: "Deleted",
        title: "Environment variable removed",
        message: `"${existing?.key ?? "Variable"}" was permanently deleted.`,
      });
      await refreshProjects();
    });
  }

  async function connectCloudflareAccount(
    accountId: string,
    apiToken: string,
    label: string,
  ) {
    await withActionFeedback("Could not connect Cloudflare account", async () => {
      const response = await apiFetch(`${API_URL}/api/v1/provider-connections/cloudflare`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account_id: accountId, api_token: apiToken, label }),
      });
      if (!response.ok) throw new Error(await readErrorDetail(response));
      setPromptModal({
        tone: "success",
        badge: "Done",
        title: "Cloudflare account connected",
        message: `Personal Cloudflare credentials verified and encrypted for "${label}".`,
      });
      await refreshProjects();
    });
  }

  async function revokeProviderConnection(connectionId: string) {
    await withActionFeedback("Could not revoke connection", async () => {
      const response = await apiFetch(
        `${API_URL}/api/v1/provider-connections/${connectionId}`,
        { method: "DELETE" },
      );
      if (!response.ok) throw new Error(await readErrorDetail(response));
      setPromptModal({
        tone: "success",
        badge: "Deleted",
        title: "Provider connection revoked",
        message: "Personal Cloudflare credentials were revoked from your workspace.",
      });
      await refreshProjects();
    });
  }

  async function enableGithubWebhook(projectId: string): Promise<WebhookActivationResult> {
    return await withActionFeedback("Could not enable GitHub webhook", async () => {
      const response = await apiFetch(
        `${API_URL}/api/v1/projects/${projectId}/github/webhook`,
        { method: "POST" },
      );
      if (!response.ok) throw new Error(await readErrorDetail(response));
      const result: WebhookActivationResult = await response.json();
      setPromptModal({
        tone: "success",
        badge: "Done",
        title: "GitHub webhook ready",
        message: `HMAC-SHA256 webhook enabled for branch "${result.branch ?? "main"}". Copy the generated secret from the Overview card.`,
      });
      await refreshProjects();
      return result;
    });
  }

  async function disableGithubWebhook(projectId: string) {
    await withActionFeedback("Could not disable GitHub webhook", async () => {
      const response = await apiFetch(
        `${API_URL}/api/v1/projects/${projectId}/github/webhook`,
        { method: "DELETE" },
      );
      if (!response.ok) throw new Error(await readErrorDetail(response));
      setPromptModal({
        tone: "success",
        badge: "Deleted",
        title: "GitHub webhook disabled",
        message: "Webhook auto-builds are now disabled and the previous secret was cleared.",
      });
      await refreshProjects();
    });
  }

  async function deleteProject(projectId: string) {
    const projectName =
      projects.find((item) => item.id === projectId)?.name ?? "Project";
    await withActionFeedback("Project deletion failed", async () => {
      const response = await apiFetch(`${API_URL}/api/v1/projects/${projectId}`, {
        method: "DELETE",
      });
      if (!response.ok) throw new Error(await readErrorDetail(response));
      setSelectedProjectId(null);
      setPromptModal({
        tone: "success",
        badge: "Deleted",
        title: "Project deleted",
        message: `"${projectName}" and all its builds, logs, and local artifacts were permanently deleted.`,
      });
      await refreshProjects();
    });
  }

  async function requestAI(
    key: string,
    path: string,
    resultField: "summary" | "diagnosis",
  ) {
    setAIBusyKey(key);
    setAIErrors((prev) => ({ ...prev, [key]: "" }));
    try {
      const response = await apiFetch(`${API_URL}${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: aiProvider }),
      });
      if (!response.ok) throw new Error(await readErrorDetail(response));
      const payload = await response.json();
      setAIResults((prev) => ({ ...prev, [key]: payload[resultField] }));
      setPromptModal({
        tone: "success",
        badge: "Done",
        title: resultField === "summary" ? "AI summary ready" : "AI diagnosis ready",
        message: `Generated using ${aiProvider === "ollama" ? "Local Ollama" : "Hosted Groq"}.`,
      });
    } catch (reason) {
      const message =
        reason instanceof Error ? reason.message : "The AI request failed.";
      setAIErrors((prev) => ({
        ...prev,
        [key]: message,
      }));
      setPromptModal({
        tone: "error",
        badge: "Error",
        title: "AI request failed",
        message,
      });
    } finally {
      setAIBusyKey(null);
    }
  }

  async function requestAIConfigSuggestion(buildId: string) {
    const key = `suggest-${buildId}`;
    setAIBusyKey(key);
    setAIErrors((prev) => ({ ...prev, [key]: "" }));
    try {
      const response = await apiFetch(`${API_URL}/api/v1/builds/${buildId}/ai/suggest-config`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: aiProvider }),
      });
      if (!response.ok) throw new Error(await readErrorDetail(response));
      const suggestion: BuildConfigSuggestion = await response.json();
      setAISuggestions((prev) => ({ ...prev, [buildId]: suggestion }));
      notifyToast(
        "info",
        "AI config proposal ready",
        "Review the proposed changes and click Apply suggested config to save.",
      );
    } catch (reason) {
      const message =
        reason instanceof Error ? reason.message : "Could not generate a config suggestion.";
      setAIErrors((prev) => ({ ...prev, [key]: message }));
      setPromptModal({
        tone: "error",
        badge: "Error",
        title: "Config suggestion failed",
        message,
      });
    } finally {
      setAIBusyKey(null);
    }
  }

  async function runStorageCleanup() {
    await withActionFeedback("Storage cleanup failed", async () => {
      const response = await apiFetch(`${API_URL}/api/v1/system/cleanup`, {
        method: "POST",
      });
      if (!response.ok) throw new Error(await readErrorDetail(response));
      const stats = await response.json();
      setPromptModal({
        tone: "success",
        badge: "Done",
        title: "Storage cleanup complete",
        message: `Cleaned ${stats.cleaned_builds} old build(s) and removed ${stats.removed_files} expired archive file(s).`,
      });
      await refreshProjects();
    });
  }

  function handleNavigate(view: WorkspaceView) {
    setActiveView(view);
    setSelectedProjectId(null);
  }

  if (!authReady) {
    return (
      <main className="auth-form-pane" style={{ minHeight: "100vh", background: "var(--bg-canvas)" }}>
        <div className="empty-state" style={{ maxWidth: 380 }}>
          <h3>Verifying session…</h3>
          <p style={{ marginBottom: 0 }}>Checking workspace authentication.</p>
        </div>
      </main>
    );
  }

  return (
    <div className="app-shell">
      <Sidebar
        activeView={activeView}
        onNavigate={handleNavigate}
        projectsCount={projects.length}
        activeBuildsCount={metrics.activeBuilds}
        deploymentsCount={metrics.totalDeployments}
        apiConnected={apiConnected}
        workerStatus={workerStatus}
        managedAuthEnabled={managedAuthEnabled}
        mobileOpen={mobileMenuOpen}
        onCloseMobile={() => setMobileMenuOpen(false)}
      />

      <div className="workspace">
        <Topbar
          activeView={activeView}
          selectedProject={selectedProject}
          onClearProject={() => setSelectedProjectId(null)}
          onSelectView={handleNavigate}
          apiConnected={apiConnected}
          workerStatus={workerStatus}
          aiProvider={aiProvider}
          aiStatus={aiStatus}
          onChangeAIProvider={setAIProvider}
          managedAuthEnabled={managedAuthEnabled}
          userEmail={userEmail}
          signingOut={signingOut}
          onSignOut={() => void performLogout()}
          onOpenMobileMenu={() => setMobileMenuOpen(true)}
        />

        <main className="page-body">
          {idleRemainingSec !== null && managedAuthEnabled && (
            <div className="banner banner-info" role="status">
              <span>
                Inactivity lock: your session will automatically sign out in{" "}
                <strong className="tabular">{idleRemainingSec}s</strong>.
              </span>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => {
                  const now = Date.now();
                  lastActivityRef.current = now;
                  setIdleRemainingSec(null);
                  try {
                    window.localStorage.setItem(LAST_ACTIVITY_KEY, String(now));
                  } catch {
                    // Ignore storage errors.
                  }
                }}
              >
                Stay signed in
              </button>
            </div>
          )}

          {error && (
            <div className="banner banner-error" role="alert">
              <span>{error}</span>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => void refreshProjects(true)}
              >
                Retry
              </button>
            </div>
          )}

          {selectedProject ? (
            <ProjectWorkbench
              project={selectedProject}
              cloudflareStatus={cloudflareStatus}
              aiProvider={aiProvider}
              aiStatus={aiStatus}
              aiBusyKey={aiBusyKey}
              aiResults={aiResults}
              aiErrors={aiErrors}
              aiSuggestions={aiSuggestions}
              buildingProject={buildingProject}
              deployingBuild={deployingBuild}
              rollingBackId={rollingBackId}
              downloadingBuild={downloadingBuild}
              onBack={() => setSelectedProjectId(null)}
              onUploadSource={uploadSource}
              onSaveConfig={saveBuildConfig}
              onStartBuild={startBuild}
              onCancelBuild={cancelBuild}
              onDownloadArtifact={downloadArtifact}
              onStartDeployment={startDeployment}
              onRollbackDeployment={rollbackDeployment}
              onDeleteSite={deleteLiveSite}
              onAddDomain={addDomain}
              onVerifyDomain={verifyDomain}
              onDeleteDomain={deleteDomain}
              onSaveEnvVar={saveEnvVar}
              onDeleteEnvVar={deleteEnvVar}
              onEnableWebhook={enableGithubWebhook}
              onDisableWebhook={disableGithubWebhook}
              onDeleteProject={deleteProject}
              onRequestSummary={(id) =>
                void requestAI(
                  `project-${id}`,
                  `/api/v1/projects/${id}/ai/summary`,
                  "summary",
                )
              }
              onRequestDiagnosis={(id) =>
                void requestAI(
                  `build-${id}`,
                  `/api/v1/builds/${id}/ai/diagnosis`,
                  "diagnosis",
                )
              }
              onRequestConfigSuggestion={(id) => void requestAIConfigSuggestion(id)}
              onApplySuggestedConfig={saveBuildConfig}
            />
          ) : activeView === "projects" ? (
            <div className="animate-in">
              <div className="page-head">
                <div>
                  <div className="eyebrow">Control Plane</div>
                  <h1 className="page-title">Projects</h1>
                  <p className="page-sub">
                    Upload archives or import public GitHub repos, review deterministic build plans, and ship to Cloudflare Pages.
                  </p>
                </div>

                <div className="page-actions">
                  <button
                    type="button"
                    className="btn btn-secondary btn-icon"
                    onClick={() => void refreshProjects(true)}
                    aria-label="Refresh projects"
                    title="Refresh workspace"
                  >
                    <svg
                      width="15"
                      height="15"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2.2"
                      className={refreshing ? "spin" : ""}
                    >
                      <path d="M21 12a9 9 0 1 1-2.64-6.36" />
                      <polyline points="21 3 21 9 15 9" />
                    </svg>
                  </button>
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => setDrawerOpen(true)}
                  >
                    + New project
                  </button>
                </div>
              </div>

              <div className="stats-strip">
                <div className="stat-card">
                  <div className="stat-label">Total Projects</div>
                  <div className="stat-value tabular">{projects.length}</div>
                  <div className="stat-note">Workspace repositories</div>
                </div>
                <div className="stat-card">
                  <div className="stat-label">Latest Builds Passed</div>
                  <div className="stat-value tabular">{metrics.passedBuilds}</div>
                  <div className="stat-note">Verified artifacts ready</div>
                </div>
                <div className="stat-card">
                  <div className="stat-label">Active Pipelines</div>
                  <div className="stat-value tabular">{metrics.activeBuilds}</div>
                  <div className="stat-note">Queued or running now</div>
                </div>
                <div className="stat-card">
                  <div className="stat-label">Live Edge Sites</div>
                  <div className="stat-value tabular">{metrics.liveSites}</div>
                  <div className="stat-note">Published to *.pages.dev</div>
                </div>
              </div>

              <div className="filter-bar">
                <div className="search-box">
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <circle cx="11" cy="11" r="8" />
                    <line x1="21" y1="21" x2="16.65" y2="16.65" />
                  </svg>
                  <input
                    type="search"
                    placeholder="Filter projects by name, framework, or file…"
                    value={searchQuery}
                    onChange={(event) => setSearchQuery(event.target.value)}
                    aria-label="Filter projects"
                  />
                </div>

                <div className="seg-tabs" role="tablist" aria-label="Filter projects by status">
                  {(
                    [
                      ["all", "All"],
                      ["ready", "Supported"],
                      ["failed", "Failed"],
                      ["empty", "No source"],
                    ] as const
                  ).map(([value, label]) => (
                    <button
                      key={value}
                      type="button"
                      className={`seg-tab ${statusFilter === value ? "active" : ""}`}
                      onClick={() => setStatusFilter(value)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              {filteredProjects.length > 0 ? (
                <div className="projects-grid">
                  {filteredProjects.map((project, index) => (
                    <ProjectCard
                      key={project.id}
                      project={project}
                      index={index}
                      onOpen={(id) => setSelectedProjectId(id)}
                    />
                  ))}
                </div>
              ) : (
                <div className="empty-state">
                  <h3>
                    {projects.length === 0
                      ? "Create your first DeployAI project"
                      : "No projects match this filter"}
                  </h3>
                  <p>
                    {projects.length === 0
                      ? "Upload a ZIP archive or import a public GitHub repository to analyze its framework and run an isolated build."
                      : "Try clearing your search query or switching the status filter."}
                  </p>
                  {projects.length === 0 && (
                    <button
                      type="button"
                      className="btn btn-signal"
                      onClick={() => setDrawerOpen(true)}
                    >
                      + New project
                    </button>
                  )}
                </div>
              )}
            </div>
          ) : activeView === "builds" ? (
            <BuildsView
              projects={projects}
              onOpenProject={(id) => {
                setActiveView("projects");
                setSelectedProjectId(id);
              }}
            />
          ) : activeView === "deployments" ? (
            <DeploymentsView
              projects={projects}
              cloudflareStatus={cloudflareStatus}
              onOpenProject={(id) => {
                setActiveView("projects");
                setSelectedProjectId(id);
              }}
              onDeleteSite={deleteLiveSite}
            />
          ) : (
            <SystemStatusView
              apiConnected={apiConnected}
              workerStatus={workerStatus}
              cloudflareStatus={cloudflareStatus}
              providerConnections={providerConnections}
              onConnectCloudflare={connectCloudflareAccount}
              onRevokeConnection={revokeProviderConnection}
              onRunCleanup={runStorageCleanup}
              aiStatus={aiStatus}
              aiProvider={aiProvider}
              onChangeAIProvider={setAIProvider}
              managedAuthEnabled={managedAuthEnabled}
              auditEvents={auditEvents}
            />
          )}
        </main>
      </div>

      <CreateProjectDrawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        onCreateZip={createZipProject}
        onImportGitHub={importGitHubProject}
      />

      <ToastViewport toasts={toasts} onDismiss={dismissToast} />
      <SystemPromptModal
        prompt={promptModal}
        onClose={() => setPromptModal(null)}
      />
    </div>
  );
}
