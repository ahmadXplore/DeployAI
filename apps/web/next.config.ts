import type { NextConfig } from "next";

const authMode =
  process.env.DEPLOYAI_AUTH_MODE?.trim().toLowerCase() ||
  (process.env.DATABASE_URL ? "neon" : "local");

process.env.NEXT_PUBLIC_DEPLOYAI_AUTH_MODE = authMode;

const nextConfig: NextConfig = {
  env: {
    NEXT_PUBLIC_DEPLOYAI_AUTH_MODE: authMode,
  },
};

export default nextConfig;
