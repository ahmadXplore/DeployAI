"use client";

import { authClient } from "./auth/client";

export async function apiFetch(input: RequestInfo | URL, init: RequestInit = {}) {
  const headers = new Headers(init.headers);
  if (process.env.NEXT_PUBLIC_DEPLOYAI_AUTH_MODE === "neon") {
    const { data, error } = await authClient.token();
    if (error) throw new Error(error.message || "Could not restore your sign-in session.");
    const token = data?.token;
    if (!token) throw new Error("Your session has expired. Sign in again to continue.");
    headers.set("Authorization", `Bearer ${token}`);
  }
  return fetch(input, { ...init, headers });
}
