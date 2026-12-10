"use client";

import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";

import { authClient } from "@/lib/auth/client";

export default function AuthPage() {
  const router = useRouter();
  const [isSignUp, setIsSignUp] = useState(false);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const result = isSignUp
        ? await authClient.signUp.email({ name: name.trim(), email: email.trim(), password })
        : await authClient.signIn.email({ email: email.trim(), password });
      if (result.error) {
        setError(result.error.message || "Authentication failed.");
        return;
      }
      router.replace("/");
      router.refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Authentication failed.");
    } finally {
      setBusy(false);
    }
  }

  if (process.env.NEXT_PUBLIC_DEPLOYAI_AUTH_MODE !== "neon") {
    return (
      <main className="auth-page">
        <section className="auth-card">
          <a className="brand auth-brand" href="/">
            <span className="brand-mark">D</span>
            <span>deploy<span className="brand-light">ai</span></span>
          </a>
          <h1>Accounts are not configured</h1>
          <p>Enable managed authentication with a Neon project to create an account.</p>
        </section>
      </main>
    );
  }

  return (
    <main className="auth-page">
      <section className="auth-card">
        <a className="brand auth-brand" href="/">
          <span className="brand-mark">D</span>
          <span>deploy<span className="brand-light">ai</span></span>
        </a>
        <div className="eyebrow">DEPLOYAI WORKSPACE</div>
        <h1>{isSignUp ? "Create your account" : "Welcome back"}</h1>
        <p>{isSignUp ? "Create an account to start managing your projects." : "Sign in to continue to your projects."}</p>
        {error && <div className="error-banner" role="alert">{error}</div>}
        <form className="auth-form" onSubmit={submit}>
          {isSignUp && (
            <label>
              Name
              <input
                value={name}
                onChange={(event) => setName(event.target.value)}
                autoComplete="name"
                required
                maxLength={100}
              />
            </label>
          )}
          <label>
            Email
            <input
              type="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              autoComplete="email"
              required
            />
          </label>
          <label>
            Password
            <input
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete={isSignUp ? "new-password" : "current-password"}
              minLength={8}
              required
            />
          </label>
          <button className="primary-button" disabled={busy}>
            {busy ? "Please wait…" : isSignUp ? "Create account" : "Sign in"}
          </button>
        </form>
        <div className="auth-switch">
          {isSignUp ? "Already have an account?" : "New to DeployAI?"}{" "}
          <button
            type="button"
            className="text-button"
            onClick={() => {
              setIsSignUp(!isSignUp);
              setError("");
            }}
          >
            {isSignUp ? "Sign in" : "Create account"}
          </button>
        </div>
      </section>
    </main>
  );
}
