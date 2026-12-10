import { createNeonAuth } from "@neon/auth/next/server";

let authInstance: ReturnType<typeof createNeonAuth> | undefined;

export function isManagedAuthEnabled() {
  const mode =
    process.env.DEPLOYAI_AUTH_MODE?.trim().toLowerCase() ||
    (process.env.DATABASE_URL ? "neon" : "local");
  return mode === "neon";
}

export function getNeonAuth() {
  if (!isManagedAuthEnabled()) {
    throw new Error("Managed Neon authentication is disabled in local mode.");
  }
  const baseUrl = process.env.NEON_AUTH_BASE_URL?.trim().replace(/\/+$/, "");
  const cookieSecret = process.env.NEON_AUTH_COOKIE_SECRET?.trim();
  if (!baseUrl || !cookieSecret || cookieSecret.length < 32) {
    throw new Error(
      "Set NEON_AUTH_BASE_URL and a 32-character NEON_AUTH_COOKIE_SECRET before enabling managed authentication.",
    );
  }
  let parsedBaseUrl: URL;
  try {
    parsedBaseUrl = new URL(baseUrl);
  } catch {
    throw new Error("NEON_AUTH_BASE_URL must be a valid HTTPS URL.");
  }
  if (parsedBaseUrl.protocol !== "https:") {
    throw new Error("NEON_AUTH_BASE_URL must be a valid HTTPS URL.");
  }
  authInstance ??= createNeonAuth({
    baseUrl,
    cookies: { secret: cookieSecret },
  });
  return authInstance;
}
