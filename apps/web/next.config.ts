import type { NextConfig } from "next";
import { loadEnvConfig } from "@next/env";
import path from "node:path";

loadEnvConfig(path.resolve(process.cwd(), "..", ".."));

const authMode =
  process.env.DEPLOYAI_AUTH_MODE?.trim().toLowerCase() ||
  (process.env.DATABASE_URL ? "neon" : "local");

const nextConfig: NextConfig = {
  env: {
    NEXT_PUBLIC_DEPLOYAI_AUTH_MODE: authMode,
  },
};

export default nextConfig;
