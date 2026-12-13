"use client";

import { ChangeEvent, DragEvent, FormEvent, useEffect, useRef, useState } from "react";

type CreateProjectDrawerProps = {
  open: boolean;
  onClose: () => void;
  onCreateZip: (name: string, file: File | null) => Promise<void>;
  onImportGitHub: (name: string, repositoryUrl: string, branch: string) => Promise<void>;
};

export function CreateProjectDrawer({
  open,
  onClose,
  onCreateZip,
  onImportGitHub,
}: CreateProjectDrawerProps) {
  const [sourceMode, setSourceMode] = useState<"zip" | "github">("zip");
  const [name, setName] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [repoUrl, setRepoUrl] = useState("");
  const [branch, setBranch] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape" && !busy) onClose();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, busy, onClose]);

  if (!open) return null;

  function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    setFile(event.target.files?.[0] ?? null);
  }

  function handleDrop(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault();
    setDragging(false);
    const dropped = event.dataTransfer.files?.[0];
    if (dropped) {
      setFile(dropped);
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      if (sourceMode === "github") {
        if (!repoUrl.trim()) throw new Error("Enter a public GitHub repository URL.");
        await onImportGitHub(name.trim(), repoUrl.trim(), branch.trim());
      } else {
        await onCreateZip(name.trim(), file);
      }
      setName("");
      setFile(null);
      setRepoUrl("");
      setBranch("");
      if (fileInputRef.current) fileInputRef.current.value = "";
      onClose();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not create project.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      className="drawer-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="create-drawer-title"
      onClick={() => !busy && onClose()}
    >
      <div className="drawer-panel" onClick={(event) => event.stopPropagation()}>
        <div className="drawer-head">
          <div>
            <div className="eyebrow" style={{ marginBottom: 2 }}>
              New Project
            </div>
            <h2 id="create-drawer-title">Add source to workspace</h2>
          </div>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={onClose}
            disabled={busy}
            aria-label="Close drawer"
          >
            ✕
          </button>
        </div>

        <div className="drawer-body">
          <div className="seg-tabs" style={{ width: "100%", display: "grid", gridTemplateColumns: "1fr 1fr", marginBottom: 18 }}>
            <button
              type="button"
              className={`seg-tab ${sourceMode === "zip" ? "active" : ""}`}
              onClick={() => {
                setSourceMode("zip");
                setError("");
              }}
            >
              Upload ZIP
            </button>
            <button
              type="button"
              className={`seg-tab ${sourceMode === "github" ? "active" : ""}`}
              onClick={() => {
                setSourceMode("github");
                setError("");
              }}
            >
              Public GitHub
            </button>
          </div>

          {error && (
            <div className="banner banner-error" role="alert">
              {error}
            </div>
          )}

          <form onSubmit={handleSubmit}>
            <div className="field">
              <label className="field-label" htmlFor="drawer-project-name">
                Project name
              </label>
              <input
                id="drawer-project-name"
                className="input"
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="e.g. Acme Marketing Site"
                maxLength={80}
                required
                autoFocus
              />
            </div>

            {sourceMode === "zip" ? (
              <div className="field">
                <span className="field-label">
                  Source archive
                  <span className="field-opt">OPTIONAL · MAX 20 MB</span>
                </span>
                <label
                  className={`dropzone ${dragging ? "dragging" : ""}`}
                  onDragOver={(event) => {
                    event.preventDefault();
                    setDragging(true);
                  }}
                  onDragLeave={() => setDragging(false)}
                  onDrop={handleDrop}
                >
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept=".zip,application/zip"
                    onChange={handleFileChange}
                  />
                  {file ? (
                    <div>
                      <div style={{ fontWeight: 700, color: "var(--signal)" }}>{file.name}</div>
                      <div className="hint" style={{ marginTop: 4 }}>
                        {(file.size / 1024 / 1024).toFixed(2)} MB · Click or drop to replace
                      </div>
                    </div>
                  ) : (
                    <div>
                      <div style={{ fontWeight: 600 }}>Drop a .zip archive here, or click to browse</div>
                      <div className="hint" style={{ marginTop: 4 }}>
                        Supports Static HTML, React + Vite, and Next.js static export
                      </div>
                    </div>
                  )}
                </label>
                {file && (
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    style={{ alignSelf: "flex-start", marginTop: 4 }}
                    onClick={() => {
                      setFile(null);
                      if (fileInputRef.current) fileInputRef.current.value = "";
                    }}
                  >
                    Clear selected ZIP
                  </button>
                )}
              </div>
            ) : (
              <>
                <div className="field">
                  <label className="field-label" htmlFor="drawer-github-url">
                    Public repository URL
                  </label>
                  <input
                    id="drawer-github-url"
                    className="input input-mono"
                    type="url"
                    value={repoUrl}
                    onChange={(event) => setRepoUrl(event.target.value)}
                    placeholder="https://github.com/owner/repository"
                    maxLength={300}
                    required
                  />
                </div>

                <div className="field">
                  <label className="field-label" htmlFor="drawer-github-branch">
                    Branch
                    <span className="field-opt">DEFAULT IF BLANK</span>
                  </label>
                  <input
                    id="drawer-github-branch"
                    className="input input-mono"
                    value={branch}
                    onChange={(event) => setBranch(event.target.value)}
                    placeholder="main"
                    maxLength={200}
                  />
                </div>
              </>
            )}

            <div className="banner banner-info" style={{ marginTop: 14, marginBottom: 18 }}>
              <span style={{ fontSize: 12 }}>
                Imported archives are scanned for path safety and framework config first. Builds never run automatically.
              </span>
            </div>

            <div style={{ display: "flex", gap: 10 }}>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={onClose}
                disabled={busy}
                style={{ flex: 1 }}
              >
                Cancel
              </button>
              <button
                type="submit"
                className="btn btn-signal"
                disabled={busy}
                style={{ flex: 1.5 }}
              >
                {busy
                  ? "Analyzing…"
                  : sourceMode === "github"
                  ? "Import & analyze"
                  : file
                  ? "Create & analyze"
                  : "Create empty project"}
              </button>
            </div>
          </form>
        </div>
      </div>
    </div>
  );
}
