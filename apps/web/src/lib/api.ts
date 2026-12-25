"use client";

import { authClient } from "./auth/client";

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

export async function apiFetch(input: RequestInfo | URL, init: RequestInit = {}) {
  const headers = new Headers(init.headers);
  if (process.env.NEXT_PUBLIC_DEPLOYAI_AUTH_MODE === "neon") {
    // Bypass @neon/auth's client getSession cache hook, which otherwise intercepts
    // /api/auth/token right after getSession() and returns { session, user } without .token.
    const { data, error } = await authClient.token({
      fetchOptions: {
        headers: {
          "X-Force-Fetch": "true",
        },
      },
    });
    if (error) throw new Error(error.message || "Could not restore your sign-in session.");
    const token = data?.token;
    if (!token) throw new Error("Your session has expired. Sign in again to continue.");
    headers.set("Authorization", `Bearer ${token}`);
  }
  return fetch(input, { ...init, headers });
}

export async function readErrorDetail(response: Response): Promise<string> {
  const payload = await response.json().catch(() => null);
  if (typeof payload?.detail === "string") {
    return payload.detail;
  }
  if (payload?.detail && typeof payload.detail?.message === "string") {
    return payload.detail.message;
  }
  return `Request failed (${response.status}).`;
}

export function createIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
}

export function formatFramework(framework: string): string {
  switch (framework) {
    case "react-vite":
      return "React + Vite";
    case "nextjs-static":
      return "Next.js Static";
    case "nextjs":
      return "Next.js (SSR)";
    case "static-html":
      return "Static HTML";
    case "unsupported-node-project":
      return "Unsupported Node.js";
    case "unsupported-project":
      return "Unsupported Archive";
    default:
      return framework
        .split("-")
        .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
        .join(" ");
  }
}

export function formatStageName(stageName: string): string {
  return stageName
    .split("_")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

export function formatRelativeDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function formatDuration(
  startedAt: string | null | undefined,
  finishedAt: string | null | undefined,
): string {
  if (!startedAt || !finishedAt) return "—";
  const start = new Date(startedAt).getTime();
  const end = new Date(finishedAt).getTime();
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return "—";
  const totalSec = Math.round((end - start) / 1000);
  if (totalSec < 60) return `${totalSec}s`;
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return `${mins}m ${secs}s`;
}
