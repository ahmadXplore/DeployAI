"use client";

import { useEffect } from "react";

export type PromptTone = "success" | "error" | "info" | "warning";

export type SystemPromptData = {
  tone: PromptTone;
  badge?: string;
  title: string;
  message: string;
  actionLabel?: string;
  actionHref?: string;
  onAction?: () => void;
};

type SystemPromptModalProps = {
  prompt: SystemPromptData | null;
  onClose: () => void;
};

export function SystemPromptModal({ prompt, onClose }: SystemPromptModalProps) {
  useEffect(() => {
    if (!prompt) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        onClose();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [prompt, onClose]);

  if (!prompt) return null;

  const badgeText =
    prompt.badge ??
    (prompt.tone === "error"
      ? "Error"
      : prompt.tone === "warning"
      ? "Warning"
      : prompt.tone === "info"
      ? "Notice"
      : "Done");

  return (
    <div
      className="prompt-backdrop"
      role={prompt.tone === "error" ? "alertdialog" : "dialog"}
      aria-modal="true"
      aria-labelledby="system-prompt-title"
      aria-describedby="system-prompt-message"
      onClick={onClose}
    >
      <div
        className={`prompt-dialog prompt-${prompt.tone}`}
        onClick={(event) => event.stopPropagation()}
      >
        <div className="prompt-top-bar" aria-hidden="true" />
        <div className="prompt-body">
          <div className="prompt-head">
            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              <span
                className={`prompt-icon prompt-icon-${prompt.tone}`}
                aria-hidden="true"
              >
                {prompt.tone === "error"
                  ? "!"
                  : prompt.tone === "warning"
                  ? "!"
                  : "✓"}
              </span>
              <span
                className={`badge ${
                  prompt.tone === "error"
                    ? "badge-err"
                    : prompt.tone === "warning"
                    ? "badge-warn"
                    : prompt.tone === "info"
                    ? "badge-signal"
                    : "badge-ok"
                }`}
              >
                {badgeText}
              </span>
            </div>

            <button
              type="button"
              className="toast-close"
              onClick={onClose}
              aria-label="Close prompt"
            >
              ✕
            </button>
          </div>

          <h2 id="system-prompt-title" className="prompt-title">
            {prompt.title}
          </h2>
          <p id="system-prompt-message" className="prompt-message">
            {prompt.message}
          </p>

          <div className="prompt-actions">
            {prompt.actionLabel && prompt.actionHref && (
              <a
                href={prompt.actionHref}
                target="_blank"
                rel="noreferrer"
                className="btn btn-secondary"
                style={{ textDecoration: "none" }}
                onClick={onClose}
              >
                {prompt.actionLabel}
              </a>
            )}
            {prompt.actionLabel && prompt.onAction && !prompt.actionHref && (
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => {
                  const fn = prompt.onAction;
                  onClose();
                  fn?.();
                }}
              >
                {prompt.actionLabel}
              </button>
            )}
            <button
              type="button"
              className={`btn ${
                prompt.tone === "error" ? "btn-primary" : "btn-signal"
              }`}
              onClick={onClose}
              autoFocus
            >
              OK
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
