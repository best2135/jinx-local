"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Download, Ellipsis, Images, Loader2, MessageSquareText, Pencil, RotateCcw, ScanLine, Trash2, Video, WandSparkles, X } from "lucide-react";

import { ConfirmDialog } from "@/components/ConfirmDialog";
import { useGeneration } from "@/components/GenerationProvider";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { saveChatImageDraft } from "@/lib/chat-storage";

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
  if (g.operation === "image_edit") return "edited";
  if (g.operation === "image_to_video") return "animated";
  return null;
}

type OperationName = "upscale_image" | "image_to_video";

const OPERATION_STATUS_PATH: Record<OperationName, "image" | "video"> = {
  upscale_image: "image",
  image_to_video: "video",
};

const OPERATION_POLL_INTERVAL_MS = 2000;

/** "Quick animate" is a one-click action with no model picker — pin it to the
 * fast Lightning I2V checkpoint rather than falling back to operations.py's
 * default (first installed image_to_video-capable model), which would
 * otherwise resolve to the slower plain wan22_i2v. */
const QUICK_ANIMATE_MODEL = "wan22_i2v_lightning";

export function ArchiveClient() {
  const router = useRouter();
  const video = useGeneration().video;
  const [generations, setGenerations] = useState<GenerationInfo[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [active, setActive] = useState<GenerationInfo | null>(null);
  const [showPrompt, setShowPrompt] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<GenerationInfo | null>(null);
  const [deleteAllOpen, setDeleteAllOpen] = useState(false);
  const [deletingAll, setDeletingAll] = useState(false);
  const [animatingId, setAnimatingId] = useState<string | null>(null);
  const [operationPendingKey, setOperationPendingKey] = useState<string | null>(null);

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
        body: JSON.stringify({
          inputArtifactId: g.id,
          model: name === "image_to_video" ? QUICK_ANIMATE_MODEL : undefined,
        }),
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

  function sendImageToChat(g: GenerationInfo, mode: "image_generate" | "image_edit") {
    saveChatImageDraft({
      prompt: g.prompt,
      mode,
      ...(mode === "image_edit" ? { generationId: g.id } : {}),
    });
    router.push("/chat");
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

  async function deleteAllGenerations() {
    setDeletingAll(true);
    setError(null);
    try {
      const res = await fetch("/api/archive", { method: "DELETE" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error ?? "couldn't delete the archive");
      setGenerations([]);
      setActive(null);
      setDeleteAllOpen(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "couldn't delete the archive");
    } finally {
      setDeletingAll(false);
    }
  }

  return (
    <div
      className="app-page mx-auto flex w-full max-w-[1400px] flex-1 flex-col gap-6"
      aria-busy={generations === null}
    >
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-border pb-5">
        <div>
          <p className="font-mono text-xs uppercase tracking-wide text-muted-foreground">Library</p>
          <h1 className="mt-2 font-display text-3xl font-semibold tracking-[-0.055em] sm:text-4xl">Archive</h1>
        </div>
        <div className="flex items-center gap-2">
          {generations === null ? (
            <Skeleton className="h-4 w-16" aria-hidden />
          ) : (
            <p className="font-mono text-xs text-muted-foreground">
              {generations.length} {generations.length === 1 ? "item" : "items"}
            </p>
          )}
          {generations && generations.length > 0 && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setDeleteAllOpen(true)}
              disabled={deletingAll}
              className="text-destructive"
            >
              <Trash2 />
              Delete all
            </Button>
          )}
        </div>
      </header>

      {error && (
        <p role="alert" className="mb-4 text-sm text-destructive">
          {error}
        </p>
      )}

      {generations === null && (
        <div role="status" aria-label="Loading archive" className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
          {Array.from({ length: 8 }, (_, index) => (
            <Card key={index} className="gap-0 overflow-hidden p-0" aria-hidden>
              <Skeleton className="aspect-square w-full rounded-none" />
              <div className="space-y-2 p-3">
                <Skeleton className="h-4 w-4/5" />
                <Skeleton className="h-3 w-3/5" />
              </div>
            </Card>
          ))}
        </div>
      )}

      {generations !== null && generations.length === 0 && !error && (
        <Card className="flex flex-col items-center gap-3 px-6 py-16 text-center text-muted-foreground">
          <span className="grid h-11 w-11 place-items-center rounded-full bg-muted">
            <Images className="size-[22px]" />
          </span>
          <p className="text-sm">Nothing here yet. Images and videos you generate land in this archive.</p>
        </Card>
      )}

      {generations && generations.length > 0 && (
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
          {generations.map((g) => (
            <Card
              key={g.id}
              className="group relative flex flex-col gap-0 overflow-hidden p-0 [contain-intrinsic-size:320px] [content-visibility:auto]"
            >
              <button
                type="button"
                onClick={() => {
                  setActive(g);
                  setShowPrompt(false);
                }}
                aria-haspopup="dialog"
                className="flex flex-1 flex-col overflow-hidden text-left"
              >
                <div className="relative aspect-square w-full overflow-hidden bg-muted">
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
                    <span className="absolute bottom-2 left-2 rounded-full bg-foreground/80 px-2 py-0.5 font-mono text-xs text-background">
                      {operationLabel(g)}
                    </span>
                  )}
                </div>
                <div className="flex flex-col gap-1 p-3">
                  <span className="truncate text-sm">{g.prompt}</span>
                  <span className="font-mono text-xs text-muted-foreground">
                    {g.kind} · {formatDate(g.created_at)}
                  </span>
                </div>
              </button>
              <a
                href={`/api/archive/${g.id}/file`}
                download={downloadName(g)}
                onClick={(e) => e.stopPropagation()}
                aria-label={`download ${g.prompt}`}
                className="absolute top-2 left-2 grid h-9 w-9 place-items-center rounded-full bg-foreground/80 text-background opacity-90 transition-opacity hover:opacity-100"
              >
                <Download className="size-[15px]" />
              </a>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setDeleteTarget(g);
                }}
                disabled={deletingId === g.id}
                aria-label={`delete ${g.prompt}`}
                className="absolute top-2 right-2 grid h-9 w-9 place-items-center rounded-full bg-foreground/80 text-background opacity-90 transition-opacity hover:opacity-100 disabled:opacity-50"
              >
                {deletingId === g.id ? (
                  <Loader2 className="size-[15px] animate-spin" />
                ) : (
                  <X className="size-[15px]" />
                )}
              </button>
            </Card>
          ))}
        </div>
      )}

      <Dialog open={active !== null} onOpenChange={(next) => !next && setActive(null)}>
        <DialogContent
          showCloseButton={false}
          className="flex max-h-[calc(100dvh-3rem)] w-[min(42rem,calc(100%-3rem))] max-w-none flex-col gap-0 overflow-hidden p-0 sm:max-w-none"
        >
          {active && (
            <>
              <div className="border-b">
                <div className="flex min-w-0 items-center justify-between gap-4 px-5 pt-3.5">
                  <DialogTitle className="min-w-0 truncate font-display text-lg font-medium">
                    {active.kind === "image" ? "Image preview" : "Video preview"}
                  </DialogTitle>
                  <DialogDescription className="sr-only">{active.prompt}</DialogDescription>
                  <Button type="button" variant="ghost" size="icon-sm" onClick={() => setActive(null)} aria-label="Close preview">
                    <X />
                  </Button>
                </div>

                <div className="flex flex-wrap items-center gap-2 px-5 pt-3 pb-3.5">
                  <Button asChild variant="outline" size="sm">
                    <a href={`/api/archive/${active.id}/file`} download={downloadName(active)}>
                      <Download />
                      Download
                    </a>
                  </Button>
                  {active.kind === "image" ? (
                    <>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => sendImageToChat(active, "image_generate")}
                      >
                        <RotateCcw />
                        Reuse prompt
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => sendImageToChat(active, "image_edit")}
                      >
                        <Pencil />
                        Edit in chat
                      </Button>
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <Button type="button" variant="outline" size="sm">
                            <Ellipsis />
                            More
                          </Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end" className="min-w-52">
                          <DropdownMenuItem onSelect={() => setShowPrompt((prev) => !prev)}>
                            <MessageSquareText />
                            {showPrompt ? "Hide prompt" : "View prompt"}
                          </DropdownMenuItem>
                          <DropdownMenuSeparator />
                          <DropdownMenuItem
                            disabled={operationPendingKey !== null}
                            onSelect={() => void runOperation("upscale_image", active)}
                          >
                            <ScanLine />
                            {operationPendingKey === `${active.id}:upscale_image` ? "Upscaling…" : "Upscale"}
                          </DropdownMenuItem>
                          <DropdownMenuItem
                            disabled={operationPendingKey !== null}
                            onSelect={() => void runOperation("image_to_video", active)}
                          >
                            <WandSparkles />
                            {operationPendingKey === `${active.id}:image_to_video` ? "Animating…" : "Quick animate"}
                          </DropdownMenuItem>
                          <DropdownMenuItem
                            disabled={animatingId === active.id}
                            onSelect={() => void animateGeneration(active)}
                          >
                            <Video />
                            {animatingId === active.id ? "Opening Video…" : "Open in Video"}
                          </DropdownMenuItem>
                          <DropdownMenuSeparator />
                          <DropdownMenuItem
                            variant="destructive"
                            disabled={deletingId === active.id}
                            onSelect={() => setDeleteTarget(active)}
                          >
                            <Trash2 />
                            {deletingId === active.id ? "Deleting…" : "Delete"}
                          </DropdownMenuItem>
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </>
                  ) : (
                    <>
                      <Button type="button" variant="outline" size="sm" onClick={() => setShowPrompt((prev) => !prev)}>
                        <MessageSquareText />
                        {showPrompt ? "Hide prompt" : "View prompt"}
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => setDeleteTarget(active)}
                        disabled={deletingId === active.id}
                        className="text-destructive"
                      >
                        <Trash2 />
                        {deletingId === active.id ? "Deleting…" : "Delete"}
                      </Button>
                    </>
                  )}
                </div>
              </div>
              <div className="flex min-h-0 flex-1 items-center justify-center overflow-auto overscroll-contain bg-muted p-4">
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
                {showPrompt && <p className="text-pretty break-words text-[15px]">{active.prompt}</p>}
                <span className="font-mono text-xs text-muted-foreground">
                  {active.model} · {formatDate(active.created_at)}
                  {operationLabel(active) && ` · ${operationLabel(active)}`}
                </span>
              </div>
            </>
          )}
        </DialogContent>
      </Dialog>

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
      <ConfirmDialog
        open={deleteAllOpen}
        title="Delete all generations?"
        description="This permanently removes every image and video in the local archive."
        confirmLabel="Delete all"
        pending={deletingAll}
        onConfirm={() => void deleteAllGenerations()}
        onClose={() => setDeleteAllOpen(false)}
      />
    </div>
  );
}
