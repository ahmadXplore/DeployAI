"use client";

import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";

import { authClient } from "@/lib/auth/client";

const LAST_ACTIVITY_KEY = "deployai:lastActivity";

export default function AuthPage() {
  const router = useRouter();
  const [isSignUp, setIsSignUp] = useState(false);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setSuccess("");
    try {
      if (isSignUp) {
        const result = await authClient.signUp.email({
          name: name.trim(),
          email: email.trim(),
          password,
        });
        if (result.error) {
          setError(result.error.message || "Account creation failed.");
          return;
        }
        setIsSignUp(false);
        setName("");
        setPassword("");
        setSuccess(
          "Account created. Check your email if verification is required, then sign in.",
        );
        return;
      }

      const result = await authClient.signIn.email({ email: email.trim(), password });
      if (result.error) {
        setError(result.error.message || "Sign-in failed.");
        return;
      }
      const tokenResult = await authClient.token({
        fetchOptions: {
          headers: {
            "X-Force-Fetch": "true",
          },
        },
      });
      if (tokenResult.error || !tokenResult.data?.token) {
        setError(
          tokenResult.error?.message ||
            "Could not start your session. Verify your email if required, then try signing in again.",
        );
        return;
      }
      try {
        window.localStorage.setItem(LAST_ACTIVITY_KEY, String(Date.now()));
      } catch {
        // Ignore storage errors in restricted browser contexts.
      }
      router.replace("/");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Authentication failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="auth-split">
      <section className="auth-showcase">
        <a
          className="rail-brand"
          href="/"
          style={{ borderBottom: 0, padding: 0 }}
        >
          <span className="brand-mark">D</span>
          <span className="brand-text">
            <span className="brand-name">
              deploy<span>ai</span>
            </span>
            <span className="brand-sub">CI/CD Platform</span>
          </span>
        </a>

        <div>
          <div className="eyebrow" style={{ color: "var(--signal-bright)", marginBottom: 10 }}>
            Deterministic Delivery
          </div>
          <h2>Bring source code. Ship verified builds.</h2>
          <p>
            Static analysis, allowlisted build plans, isolated Docker execution, and Cloudflare Pages publishing in one focused workspace.
          </p>

          <div className="auth-steps">
            <div className="auth-step-item">
              <span className="auth-step-num">01</span>
              <div>
                <strong>Ingest &amp; validate</strong>
                <span>ZIP security checks &amp; public GitHub archive import.</span>
              </div>
            </div>
            <div className="auth-step-item">
              <span className="auth-step-num">02</span>
              <div>
                <strong>Isolated 6-stage pipeline</strong>
                <span>Non-root, read-only Docker execution with live logs.</span>
              </div>
            </div>
            <div className="auth-step-item">
              <span className="auth-step-num">03</span>
              <div>
                <strong>Owner-scoped isolation</strong>
                <span>Sessions auto-lock after 20 minutes of inactivity.</span>
              </div>
            </div>
          </div>
        </div>

        <div className="mono" style={{ fontSize: 11, color: "#6e7681" }}>
          DeployAI Workspace · Owner-scoped EdDSA Authentication
        </div>
      </section>

      <section className="auth-form-pane">
        <div className="auth-card">
          {process.env.NEXT_PUBLIC_DEPLOYAI_AUTH_MODE !== "neon" ? (
            <>
              <div className="eyebrow">Local Mode Active</div>
              <h1>Accounts are disabled</h1>
              <p className="page-sub" style={{ marginBottom: 20 }}>
                DeployAI is running in unauthenticated localhost mode. Configure Neon Managed Auth in your root <code>.env</code> to enable accounts.
              </p>
              <a
                href="/"
                className="btn btn-primary"
                style={{ width: "100%", textDecoration: "none" }}
              >
                Return to Workspace →
              </a>
            </>
          ) : (
            <>
              <div className="eyebrow">Workspace Access</div>
              <h1>{isSignUp ? "Create your account" : "Welcome back"}</h1>
              <p className="page-sub" style={{ marginBottom: 20 }}>
                {isSignUp
                  ? "Register to manage owner-scoped projects and deployments."
                  : "Sign in to access your projects and build pipelines."}
              </p>

              <div
                className="seg-tabs"
                style={{
                  width: "100%",
                  display: "grid",
                  gridTemplateColumns: "1fr 1fr",
                  marginBottom: 18,
                }}
              >
                <button
                  type="button"
                  className={`seg-tab ${!isSignUp ? "active" : ""}`}
                  onClick={() => {
                    setIsSignUp(false);
                    setError("");
                    setSuccess("");
                  }}
                >
                  Sign in
                </button>
                <button
                  type="button"
                  className={`seg-tab ${isSignUp ? "active" : ""}`}
                  onClick={() => {
                    setIsSignUp(true);
                    setError("");
                    setSuccess("");
                  }}
                >
                  Create account
                </button>
              </div>

              {error && (
                <div className="banner banner-error" role="alert">
                  {error}
                </div>
              )}
              {success && (
                <div className="banner banner-success" role="status">
                  {success}
                </div>
              )}

              <form onSubmit={submit}>
                {isSignUp && (
                  <div className="field">
                    <label className="field-label" htmlFor="auth-name">
                      Full name
                    </label>
                    <input
                      id="auth-name"
                      className="input"
                      value={name}
                      onChange={(event) => setName(event.target.value)}
                      autoComplete="name"
                      required
                      maxLength={100}
                    />
                  </div>
                )}

                <div className="field">
                  <label className="field-label" htmlFor="auth-email">
                    Email address
                  </label>
                  <input
                    id="auth-email"
                    className="input"
                    type="email"
                    value={email}
                    onChange={(event) => setEmail(event.target.value)}
                    autoComplete="email"
                    required
                  />
                </div>

                <div className="field">
                  <label className="field-label" htmlFor="auth-password">
                    Password
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ height: 20, padding: "0 4px", fontSize: 11 }}
                      onClick={() => setShowPassword((prev) => !prev)}
                    >
                      {showPassword ? "Hide" : "Show"}
                    </button>
                  </label>
                  <input
                    id="auth-password"
                    className="input"
                    type={showPassword ? "text" : "password"}
                    value={password}
                    onChange={(event) => setPassword(event.target.value)}
                    autoComplete={isSignUp ? "new-password" : "current-password"}
                    minLength={8}
                    required
                  />
                </div>

                <button
                  type="submit"
                  className="btn btn-signal"
                  style={{ width: "100%", marginTop: 6 }}
                  disabled={busy}
                >
                  {busy
                    ? "Please wait…"
                    : isSignUp
                    ? "Create account →"
                    : "Sign in →"}
                </button>
              </form>
            </>
          )}
        </div>
      </section>
    </main>
  );
}
