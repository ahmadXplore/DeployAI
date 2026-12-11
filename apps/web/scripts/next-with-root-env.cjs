const path = require("node:path");
const { spawn } = require("node:child_process");
const { loadEnvConfig } = require("@next/env");

const command = process.argv[2];
if (!["dev", "build", "start"].includes(command)) {
  throw new Error("Pass one of the supported Next.js commands: dev, build, or start.");
}

const repositoryRoot = path.resolve(__dirname, "..", "..", "..");
loadEnvConfig(repositoryRoot, command === "dev");

const nextCli = require.resolve("next/dist/bin/next");
const next = spawn(process.execPath, [nextCli, ...process.argv.slice(2)], {
  env: process.env,
  stdio: "inherit",
});

next.on("error", (error) => {
  console.error(`Could not start Next.js: ${error.message}`);
  process.exitCode = 1;
});

next.on("exit", (code, signal) => {
  process.exitCode = signal ? 1 : code ?? 1;
});
