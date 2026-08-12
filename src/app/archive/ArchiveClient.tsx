"use client";

import { useEffect, useRef, useState } from "react";

import { ConfirmDialog } from "@/components/ConfirmDialog";
import { EmptyState, InlineNotice, PageHeader } from "@/components/ui/Primitives";

interface GenerationInfo {
  id: string;
  kind: "image" | "video";
  model: string;
  prompt: string;
  created_at: string;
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

export function ArchiveClient() {
  const [generations, setGenerations] = useState<GenerationInfo[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [active, setActive] = useState<GenerationInfo | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<GenerationInfo | null>(null);
  const previewDialogRef = useRef<HTMLDialogElement>(null);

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
      className="app-page app-route--archive mx-auto flex w-full max-w-[1400px] flex-1 flex-col gap-6 px-4 py-6 sm:px-7 sm:py-8"
      aria-busy={generations === null}
    >
      <PageHeader>
        <div>
          <h1 className="page-title">Archive</h1>
          <p className="mt-1 text-sm text-text-secondary">Images and videos generated on this machine.</p>
        </div>
        <span className="badge">{generations === null ? "Loading" : `${generations.length} ${generations.length === 1 ? "item" : "items"}`}</span>
      </PageHeader>

      {error && <InlineNotice tone="danger">{error}</InlineNotice>}

      {generations === null && (
        <p role="status" className="text-sm text-text-secondary">
          Loading archive…
        </p>
      )}

      {generations !== null && generations.length === 0 && !error && (
        <EmptyState className="border-y border-border-subtle">
          <span className="grid h-11 w-11 place-items-center rounded-lg border border-border-default bg-surface-subtle">
            <EmptyIcon />
          </span>
          <h2 className="section-title">No generated media yet</h2>
          <p>Images and videos you create will be stored here.</p>
        </EmptyState>
      )}

      {generations && generations.length > 0 && (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {generations.map((g) => (
            <article
              key={g.id}
              className="app-archive-card group relative flex flex-col border border-border-default bg-surface [contain-intrinsic-size:320px] [content-visibility:auto]"
            >
              <button
                type="button"
                onClick={() => setActive(g)}
                aria-haspopup="dialog"
                className="flex flex-1 flex-col overflow-hidden text-left"
              >
                <div className="aspect-square w-full overflow-hidden bg-surface-subtle">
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
                className="absolute top-2 left-2 grid h-11 w-11 place-items-center rounded-md border border-white/15 bg-black/70 text-white opacity-90 backdrop-blur-sm transition-opacity hover:opacity-100"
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
                className="absolute top-2 right-2 grid h-11 w-11 place-items-center rounded-md border border-white/15 bg-black/70 text-white opacity-90 backdrop-blur-sm transition-opacity hover:opacity-100 disabled:opacity-50"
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
        className="dialog-shell app-archive-dialog m-auto max-h-[calc(100dvh-2rem)] w-[min(48rem,calc(100%-2rem))] overscroll-contain p-0"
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
            <div className="flex flex-col gap-3 border-b border-border-default px-5 py-3.5 sm:flex-row sm:items-center sm:justify-between">
              <h2 id="archive-preview-title" className="font-display text-lg font-semibold">
                {active.kind === "image" ? "Image" : "Video"}
              </h2>
              <div className="flex flex-wrap items-center gap-2">
                <a
                  href={`/api/archive/${active.id}/file`}
                  download={downloadName(active)}
                  className="btn btn--outline btn--sm"
                >
                  Download
                </a>
                <button
                  type="button"
                  onClick={() => setDeleteTarget(active)}
                  disabled={deletingId === active.id}
                  className="btn btn--danger btn--sm disabled:opacity-50"
                >
                  {deletingId === active.id ? "Deleting…" : "Delete"}
                </button>
                <button type="button" onClick={closePreview} className="btn btn--outline btn--sm">
                  Close
                </button>
              </div>
            </div>
            <div className="flex min-h-0 flex-1 items-center justify-center overflow-auto bg-canvas p-4 overscroll-contain">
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
              </span>
            </div>
          </div>
        )}
      </dialog>

      <ConfirmDialog
        open={deleteTarget !== null}
        title="Delete this generation?"
        description={
          deleteTarget
            ? `This permanently removes “${deleteTarget.prompt}” and its local file.`
            : "This permanently removes the generation and its local file."
        }
        confirmLabel="Delete generation"
        pending={deleteTarget !== null && deletingId === deleteTarget.id}
        onConfirm={() => void confirmDelete()}
        onClose={() => setDeleteTarget(null)}
      />
    </div>
  );
}
