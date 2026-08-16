"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { ConfirmDialog } from "@/components/ConfirmDialog";
import { useGeneration } from "@/components/GenerationProvider";

interface GenerationInfo {
  id: string;
  kind: "image" | "video";
  model: string;
  prompt: string;
  created_at: string;
  job_id?: string | null;
  parent_id?: string | null;
  operation?: string | null;
}

function EmptyIcon() {
  return (
    <svg aria-hidden width="26" height="26" viewBox="0 0 24 24" fill="none">
      <rect x="3.5" y="4.5" width="17" height="15" rx="3" stroke="currentColor" strokeWidth="1.4" />
      <circle cx="9" cy="10" r="1.6" stroke="currentColor" strokeWidth="1.4" />
      <path d="m5 17 4.5-5 3.5 4 2.5-3 3.5 4" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" />
    </svg>
  );
}

function formatDate(iso: string) {
  return new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function downloadName(g: GenerationInfo) {
  const ext = g.kind === "image" ? "png" : "mp4";
  return `jinx-${g.kind}-${g.model}-${g.id}.${ext}`;
}

/** Human label for a derived artifact's `operation` field (see api/operations.py) — null for an ordinary generation. */
function operationLabel(g: GenerationInfo): string | null {
  if (g.operation === "upscale_image") return "upscaled";
  if (g.operation === "image_to_video") return "animated";
  return null;
}

function DownloadIcon() {
  return (
    <svg aria-hidden width="13" height="13" viewBox="0 0 24 24" fill="none">
      <path
        d="M12 4v11m0 0 4-4m-4 4-4-4M5 19h14"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

type OperationName = "upscale_image" | "image_to_video";

const OPERATION_STATUS_PATH: Record<OperationName, "image" | "video"> = {
  upscale_image: "image",
  image_to_video: "video",
};

const OPERATION_POLL_INTERVAL_MS = 2000;

export function ArchiveClient() {
  const router = useRouter();
  const video = useGeneration().video;
  const [generations, setGenerations] = useState<GenerationInfo[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [active, setActive] = useState<GenerationInfo | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<GenerationInfo | null>(null);
  const [animatingId, setAnimatingId] = useState<string | null>(null);
  const [operationPendingKey, setOperationPendingKey] = useState<string | null>(null);
  const previewDialogRef = useRef<HTMLDialogElement>(null);

  async function refreshGenerations() {
    try {
      const res = await fetch("/api/archive");
      const data = await res.json();
      if (res.ok) setGenerations(data.generations ?? []);
    } catch {
      // best-effort refresh — the operation itself already succeeded
    }
  }

  /**
   * One-click cross-modal operation (see api/operations.py) — starts the
   * job, then polls in place until it's done and refreshes the archive list
   * so the new provenance-linked artifact appears. Unlike GenerationProvider's
   * image/video polling, this doesn't survive navigation: if the user leaves
   * the page mid-poll the job still finishes server-side, it just won't
   * auto-refresh here — reloading /archive shows it once done.
   */
  async function runOperation(name: OperationName, g: GenerationInfo) {
    const key = `${g.id}:${name}`;
    setOperationPendingKey(key);
    setError(null);
    try {
      const res = await fetch(`/api/operations/${name}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ inputArtifactId: g.id }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "couldn't start that");

      const statusPath = OPERATION_STATUS_PATH[name];
      for (;;) {
        await new Promise((resolve) => setTimeout(resolve, OPERATION_POLL_INTERVAL_MS));
        const statusRes = await fetch(`/api/${statusPath}/status/${data.job_id}`);
        const statusData = await statusRes.json();
        if (!statusRes.ok) throw new Error(statusData.error ?? "couldn't check status");
        if (statusData.status === "done") break;
        if (statusData.status === "error" || statusData.status === "cancelled" || statusData.status === "interrupted") {
          throw new Error(statusData.error ?? `${name} didn't finish (${statusData.status})`);
        }
      }
      await refreshGenerations();
    } catch (err) {
      setError(err instanceof Error ? err.message : "couldn't complete that operation");
    } finally {
      setOperationPendingKey(null);
    }
  }

  async function animateGeneration(g: GenerationInfo) {
    setAnimatingId(g.id);
    setError(null);
    try {
      const res = await fetch(`/api/archive/${g.id}/file`);
      if (!res.ok) throw new Error("couldn't load that image");
      const blob = await res.blob();
      const base64 = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onloadend = () => resolve(String(reader.result).split(",")[1] ?? "");
        reader.onerror = () => reject(new Error("couldn't read that image"));
        reader.readAsDataURL(blob);
      });
      video.setSourceImage(base64);
      video.setPrompt(g.prompt);
      router.push("/video");
    } catch (err) {
      setError(err instanceof Error ? err.message : "couldn't animate that image");
    } finally {
      setAnimatingId(null);
    }
  }

  useEffect(() => {
    (async () => {
      try {
        const res = await fetch("/api/archive");
        const data = await res.json();
        if (!res.ok) throw new Error(data.error ?? "couldn't load your archive");
        setGenerations(data.generations ?? []);
      } catch (err) {
        setError(err instanceof Error ? err.message : "couldn't load your archive");
        setGenerations([]);
      }
    })();
  }, []);

  useEffect(() => {
    const dialog = previewDialogRef.current;
    if (!dialog) return;

    if (active && !dialog.open) dialog.showModal();
    if (!active && dialog.open) dialog.close();
  }, [active]);

  function closePreview() {
    previewDialogRef.current?.close();
    setActive(null);
  }

  async function deleteGeneration(id: string): Promise<boolean> {
    setDeletingId(id);
    setError(null);
    try {
      const res = await fetch(`/api/archive/${id}`, { method: "DELETE" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error ?? "couldn't delete that");
      setGenerations((prev) => (prev ? prev.filter((g) => g.id !== id) : prev));
      setActive((prev) => (prev?.id === id ? null : prev));
      return true;
    } catch (err) {
      setError(err instanceof Error ? err.message : "couldn't delete that");
      return false;
    } finally {
      setDeletingId(null);
    }
  }

  async function confirmDelete() {
    if (!deleteTarget) return;
    const deleted = await deleteGeneration(deleteTarget.id);
    if (deleted) setDeleteTarget(null);
  }

  return (
    <div
      className="app-page app-route--archive mx-auto flex w-full max-w-[1400px] flex-1 flex-col gap-6 px-4 py-7 sm:px-7 sm:py-8"
      aria-busy={generations === null}
    >
      <header className="app-route-heading flex flex-wrap items-end justify-between gap-4 border-b border-rule pb-5">
        <div>
          <p className="eyebrow">Library</p>
          <h1 className="mt-2 font-display text-3xl font-semibold tracking-[-0.055em] sm:text-4xl">Archive</h1>
        </div>
        <p className="mono-label">{generations === null ? "loading" : `${generations.length} ${generations.length === 1 ? "item" : "items"}`}</p>
      </header>

      {error && (
        <p role="alert" className="mb-4 text-sm text-accent-ink">
          {error}
        </p>
      )}

      {generations === null && (
        <p role="status" className="text-sm text-ink-2">
          loading archive…
        </p>
      )}

      {generations !== null && generations.length === 0 && !error && (
        <div className="card flex flex-col items-center gap-3 px-6 py-16 text-center text-ink-2">
          <span className="grid h-11 w-11 place-items-center rounded-full bg-paper-2">
            <EmptyIcon />
          </span>
          <p className="text-sm">Nothing here yet. Images and videos you generate land in this archive.</p>
        </div>
      )}

      {generations && generations.length > 0 && (
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
          {generations.map((g) => (
            <article
              key={g.id}
              className="app-archive-card card group relative flex flex-col [contain-intrinsic-size:320px] [content-visibility:auto]"
            >
              <button
                type="button"
                onClick={() => setActive(g)}
                aria-haspopup="dialog"
                className="flex flex-1 flex-col overflow-hidden text-left"
              >
                <div className="relative aspect-square w-full overflow-hidden bg-paper-2">
                  {g.kind === "image" ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img
                      src={`/api/archive/${g.id}/file`}
                      alt={g.prompt}
                      width={512}
                      height={512}
                      loading="lazy"
                      decoding="async"
                      className="h-full w-full object-cover"
                    />
                  ) : (
                    <video
                      src={`/api/archive/${g.id}/file`}
                      muted
                      playsInline
                      preload="metadata"
                      aria-label={`Video preview: ${g.prompt}`}
                      className="h-full w-full object-cover"
                    />
                  )}
                  {operationLabel(g) && (
                    <span className="mono-label absolute bottom-2 left-2 rounded-full bg-ink/80 px-2 py-0.5 text-paper">
                      {operationLabel(g)}
                    </span>
                  )}
                </div>
                <div className="flex flex-col gap-1 p-3">
                  <span className="truncate text-sm">{g.prompt}</span>
                  <span className="mono-label">
                    {g.kind} · {formatDate(g.created_at)}
                  </span>
                </div>
              </button>
              <a
                href={`/api/archive/${g.id}/file`}
                download={downloadName(g)}
                onClick={(e) => e.stopPropagation()}
                aria-label={`download ${g.prompt}`}
                className="absolute top-2 left-2 grid h-11 w-11 place-items-center rounded-full bg-ink/80 text-paper opacity-90 transition-opacity hover:opacity-100"
              >
                <DownloadIcon />
              </a>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setDeleteTarget(g);
                }}
                disabled={deletingId === g.id}
                aria-label={`delete ${g.prompt}`}
                className="absolute top-2 right-2 grid h-11 w-11 place-items-center rounded-full bg-ink/80 text-paper opacity-90 transition-opacity hover:opacity-100 disabled:opacity-50"
              >
                {deletingId === g.id ? (
                  <span className="mono-label text-[10px]">…</span>
                ) : (
                  <svg aria-hidden width="13" height="13" viewBox="0 0 24 24" fill="none">
                    <path d="M6 6l12 12M18 6L6 18" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
                  </svg>
                )}
              </button>
            </article>
          ))}
        </div>
      )}

      <dialog
        ref={previewDialogRef}
        aria-labelledby="archive-preview-title"
        className="app-archive-dialog m-auto max-h-[calc(100dvh-3rem)] w-[min(42rem,calc(100%-3rem))] overflow-hidden rounded-[var(--radius-card)] border border-rule bg-paper p-0 text-ink shadow-2xl backdrop:bg-black/70"
        onCancel={(event) => {
          event.preventDefault();
          closePreview();
        }}
        onClose={() => setActive(null)}
        onClick={(event) => {
          if (event.target === event.currentTarget) closePreview();
        }}
      >
        {active && (
          <div className="flex max-h-[calc(100dvh-3rem)] min-w-0 flex-col overflow-hidden">
            <div className="flex flex-col gap-3 border-b border-rule px-5 py-3.5 sm:flex-row sm:items-center sm:justify-between">
              <h2 id="archive-preview-title" className="font-display text-lg font-semibold">
                {active.kind === "image" ? "image" : "video"}
              </h2>
              <div className="flex flex-wrap items-center gap-2">
                <a
                  href={`/api/archive/${active.id}/file`}
                  download={downloadName(active)}
                  className="btn btn--outline btn--sm"
                >
                  download
                </a>
                {active.kind === "image" && (
                  <>
                    <button
                      type="button"
                      onClick={() => void runOperation("upscale_image", active)}
                      disabled={operationPendingKey !== null}
                      className="btn btn--outline btn--sm disabled:opacity-50"
                    >
                      {operationPendingKey === `${active.id}:upscale_image` ? "upscaling…" : "upscale"}
                    </button>
                    <button
                      type="button"
                      onClick={() => void runOperation("image_to_video", active)}
                      disabled={operationPendingKey !== null}
                      className="btn btn--outline btn--sm disabled:opacity-50"
                    >
                      {operationPendingKey === `${active.id}:image_to_video` ? "animating…" : "quick animate"}
                    </button>
                    <button
                      type="button"
                      onClick={() => void animateGeneration(active)}
                      disabled={animatingId === active.id}
                      className="btn btn--outline btn--sm disabled:opacity-50"
                    >
                      {animatingId === active.id ? "loading…" : "animate this image"}
                    </button>
                  </>
                )}
                <button
                  type="button"
                  onClick={() => setDeleteTarget(active)}
                  disabled={deletingId === active.id}
                  className="btn btn--outline btn--sm text-accent-ink disabled:opacity-50"
                >
                  {deletingId === active.id ? "deleting…" : "delete"}
                </button>
                <button type="button" onClick={closePreview} className="btn btn--outline btn--sm">
                  close
                </button>
              </div>
            </div>
            <div className="flex min-h-0 flex-1 items-center justify-center overflow-auto bg-paper-2 p-4 overscroll-contain">
              {active.kind === "image" ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  src={`/api/archive/${active.id}/file`}
                  alt={active.prompt}
                  width={1024}
                  height={1024}
                  className="max-h-[60vh] w-full rounded-md object-contain"
                />
              ) : (
                <video
                  src={`/api/archive/${active.id}/file`}
                  controls
                  aria-label={`Generated video: ${active.prompt}`}
                  className="max-h-[60vh] w-full rounded-md"
                />
              )}
            </div>
            <div className="flex flex-col gap-1 px-5 py-3.5">
              <p className="break-words text-[15px] text-pretty">{active.prompt}</p>
              <span className="mono-label">
                {active.model} · {formatDate(active.created_at)}
                {operationLabel(active) && ` · ${operationLabel(active)}`}
              </span>
            </div>
          </div>
        )}
      </dialog>

      <ConfirmDialog
        open={deleteTarget !== null}
        title="delete this generation?"
        description={
          deleteTarget
            ? `This permanently removes “${deleteTarget.prompt}” and its local file.`
            : "This permanently removes the generation and its local file."
        }
        confirmLabel="delete generation"
        pending={deleteTarget !== null && deletingId === deleteTarget.id}
        onConfirm={() => void confirmDelete()}
        onClose={() => setDeleteTarget(null)}
      />
    </div>
  );
}
