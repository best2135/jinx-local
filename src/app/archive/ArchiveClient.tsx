"use client";

import { useEffect, useState } from "react";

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

  async function deleteGeneration(id: string) {
    setDeletingId(id);
    try {
      const res = await fetch(`/api/archive/${id}`, { method: "DELETE" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error ?? "couldn't delete that");
      setGenerations((prev) => (prev ? prev.filter((g) => g.id !== id) : prev));
      setActive((prev) => (prev?.id === id ? null : prev));
    } catch (err) {
      setError(err instanceof Error ? err.message : "couldn't delete that");
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <div className="mx-auto w-full max-w-6xl flex-1 px-6 py-8">
      <div className="mb-6 flex items-center justify-between">
        <h1 className="font-display text-base font-semibold">archive</h1>
        {generations && generations.length > 0 && (
          <span className="mono-label rounded-full bg-paper-2 px-2.5 py-1">
            {generations.length} generation{generations.length === 1 ? "" : "s"}
          </span>
        )}
      </div>

      {error && (
        <p role="alert" className="mb-4 text-sm text-accent-ink">
          {error}
        </p>
      )}

      {generations === null && <p className="text-sm text-ink-2">loading…</p>}

      {generations !== null && generations.length === 0 && !error && (
        <div className="card flex flex-col items-center gap-3 px-6 py-16 text-center text-ink-2">
          <span className="grid h-11 w-11 place-items-center rounded-full bg-paper-2">
            <EmptyIcon />
          </span>
          <p className="text-sm">nothing here yet — images and videos you generate land in this archive.</p>
        </div>
      )}

      {generations && generations.length > 0 && (
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
          {generations.map((g) => (
            <div key={g.id} className="card group relative flex flex-col overflow-hidden transition-shadow hover:shadow-sm">
              <button
                type="button"
                onClick={() => setActive(g)}
                className="flex flex-1 flex-col overflow-hidden text-left"
              >
                <div className="aspect-square w-full overflow-hidden bg-paper-2">
                  {g.kind === "image" ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img
                      src={`/api/archive/${g.id}/file`}
                      alt={g.prompt}
                      className="h-full w-full object-cover transition-transform group-hover:scale-105"
                    />
                  ) : (
                    <video
                      src={`/api/archive/${g.id}/file`}
                      muted
                      playsInline
                      preload="metadata"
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
                className="absolute top-2 left-2 grid h-7 w-7 place-items-center rounded-full bg-ink/60 text-paper opacity-0 transition-opacity group-hover:opacity-100 hover:bg-ink/80 focus-visible:opacity-100"
              >
                <DownloadIcon />
              </a>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  deleteGeneration(g.id);
                }}
                disabled={deletingId === g.id}
                aria-label={`delete ${g.prompt}`}
                className="absolute top-2 right-2 grid h-7 w-7 place-items-center rounded-full bg-ink/60 text-paper opacity-0 transition-opacity group-hover:opacity-100 hover:bg-ink/80 focus-visible:opacity-100 disabled:opacity-50"
              >
                {deletingId === g.id ? (
                  <span className="mono-label text-[10px]">…</span>
                ) : (
                  <svg aria-hidden width="13" height="13" viewBox="0 0 24 24" fill="none">
                    <path d="M6 6l12 12M18 6L6 18" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
                  </svg>
                )}
              </button>
            </div>
          ))}
        </div>
      )}

      {active && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={active.prompt}
          className="fixed inset-0 z-50 flex items-center justify-center bg-ink/60 p-6"
          onClick={() => setActive(null)}
        >
          <div
            className="card flex max-h-full w-full max-w-2xl flex-col overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-rule px-5 py-3.5">
              <h2 className="font-display text-base font-semibold">{active.kind === "image" ? "image" : "video"}</h2>
              <div className="flex items-center gap-2">
                <a
                  href={`/api/archive/${active.id}/file`}
                  download={downloadName(active)}
                  className="btn btn--outline btn--sm"
                >
                  download
                </a>
                <button
                  type="button"
                  onClick={() => deleteGeneration(active.id)}
                  disabled={deletingId === active.id}
                  className="btn btn--outline btn--sm text-accent-ink disabled:opacity-50"
                >
                  {deletingId === active.id ? "deleting…" : "delete"}
                </button>
                <button type="button" onClick={() => setActive(null)} className="btn btn--outline btn--sm">
                  close
                </button>
              </div>
            </div>
            <div className="flex items-center justify-center bg-paper-2 p-4">
              {active.kind === "image" ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  src={`/api/archive/${active.id}/file`}
                  alt={active.prompt}
                  className="max-h-[60vh] w-full rounded-md object-contain"
                />
              ) : (
                <video
                  src={`/api/archive/${active.id}/file`}
                  controls
                  autoPlay
                  className="max-h-[60vh] w-full rounded-md"
                />
              )}
            </div>
            <div className="flex flex-col gap-1 px-5 py-3.5">
              <p className="text-[15px] text-pretty">{active.prompt}</p>
              <span className="mono-label">
                {active.model} · {formatDate(active.created_at)}
              </span>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
