"use client";

export type ToastTone = "success" | "error" | "info" | "warning";

export type ToastItem = {
  id: string;
  tone: ToastTone;
  title: string;
  message: string;
  actionLabel?: string;
  actionHref?: string;
  onAction?: () => void;
};

type ToastViewportProps = {
  toasts: ToastItem[];
  onDismiss: (id: string) => void;
};

export function ToastViewport({ toasts, onDismiss }: ToastViewportProps) {
  if (toasts.length === 0) return null;

  return (
    <aside
      className="toast-viewport"
      aria-label="System notifications"
      aria-live="polite"
    >
      {toasts.map((toast) => (
        <div
          key={toast.id}
          className={`toast-card toast-${toast.tone}`}
          role={toast.tone === "error" ? "alert" : "status"}
        >
          <div className="toast-accent" aria-hidden="true" />
          <div className="toast-content">
            <div className="toast-head">
              <div className="toast-title-row">
                <span className={`toast-dot toast-dot-${toast.tone}`} aria-hidden="true" />
                <strong className="toast-title">{toast.title}</strong>
              </div>
              <button
                type="button"
                className="toast-close"
                onClick={() => onDismiss(toast.id)}
                aria-label={`Dismiss ${toast.title}`}
              >
                ✕
              </button>
            </div>
            <p className="toast-message">{toast.message}</p>
            {(toast.actionHref || toast.onAction) && toast.actionLabel && (
              <div className="toast-actions">
                {toast.actionHref ? (
                  <a
                    href={toast.actionHref}
                    target="_blank"
                    rel="noreferrer"
                    className="btn btn-secondary btn-sm"
                    style={{ textDecoration: "none", height: 26, fontSize: 11.5 }}
                  >
                    {toast.actionLabel}
                  </a>
                ) : (
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    style={{ height: 26, fontSize: 11.5 }}
                    onClick={() => {
                      toast.onAction?.();
                      onDismiss(toast.id);
                    }}
                  >
                    {toast.actionLabel}
                  </button>
                )}
              </div>
            )}
          </div>
        </div>
      ))}
    </aside>
  );
}
