"use client";

import {
  Check,
  CircleAlert,
  FolderOpen,
  HardDrive,
  LoaderCircle,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  X,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { useJinxClient } from "@/components/JinxClientProvider";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import type { JinxLibraryValidation, JinxStorageMoveStatus, JinxStorageStatus } from "@/lib/jinx-client/types";
import {
  canStartLibraryMove,
  formatLibraryBytes,
  libraryMoveActionAvailability,
  libraryMoveStatusLabel,
} from "./library-storage-utils";

const MOVE_POLL_INTERVAL_MS = 1200;

type NativeFolderPickerWindow = Window & {
  __JINX_NATIVE_FILE_DIALOGS__?: {
    pickFolder?: () => Promise<string | null>;
  };
};

type PendingAction = "refresh" | "choose" | "validate" | "move" | "resume" | "cancel" | "rollback" | null;

const TERMINAL_MOVE_JOB_STATUSES: readonly JinxStorageMoveStatus["status"][] = [
  "done",
  "error",
  "cancelled",
  "interrupted",
];

function nativeFolderPicker(): (() => Promise<string | null>) | null {
  if (typeof window === "undefined") return null;
  const picker = (window as NativeFolderPickerWindow).__JINX_NATIVE_FILE_DIALOGS__?.pickFolder;
  return typeof picker === "function" ? picker : null;
}

function formatCount(value: number, noun: string): string {
  return `${value.toLocaleString()} ${noun}${value === 1 ? "" : "s"}`;
}

function validationBadge(validation: JinxLibraryValidation): { label: string; variant: "secondary" | "outline" | "destructive" } {
  if (!validation.valid) return { label: "Needs attention", variant: "destructive" };
  if (validation.status === "ready") return { label: "Ready", variant: "secondary" };
  return { label: "Can be used", variant: "outline" };
}

function currentLocation(status: JinxStorageStatus | null): string {
  if (!status) return "Reading local storage…";
  if (status.mode === "self-hosted") return "Managed by the self-hosted deployment";
  return status.root ?? "No Library selected yet";
}

function moveStatusTone(status: string): "secondary" | "outline" | "destructive" {
  if (status === "done") return "secondary";
  if (status === "error" || status === "interrupted") return "destructive";
  return "outline";
}

function pathForMove(status: JinxStorageStatus | null, target: string): string {
  return target.trim() || status?.move.target_root || "";
}

export function LibraryStorageSettings({ isDesktop }: { isDesktop: boolean }) {
  const client = useJinxClient();
  const [storage, setStorage] = useState<JinxStorageStatus | null>(null);
  const [destination, setDestination] = useState<string | null>(null);
  const [destinationValidation, setDestinationValidation] = useState<JinxLibraryValidation | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [jobStatus, setJobStatus] = useState<JinxStorageMoveStatus | null>(null);
  const [pendingAction, setPendingAction] = useState<PendingAction>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const next = await client.storage.get();
      setStorage(next);
      setError(null);
      return next;
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't read Library storage");
      return null;
    } finally {
      setLoading(false);
    }
  }, [client]);

  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      void refresh();
    });
    return () => window.cancelAnimationFrame(frame);
  }, [refresh]);

  useEffect(() => {
    if (!jobId) return;
    let stopped = false;
    let timer: number | undefined;

    const poll = async () => {
      if (stopped) return;
      try {
        const next = await client.storage.getMoveStatus(jobId);
        if (stopped) return;
        setJobStatus(next);
        setStorage((current) => (current ? { ...current, move: next.move } : current));

        if (TERMINAL_MOVE_JOB_STATUSES.includes(next.status)) {
          await refresh();
          if (stopped) return;
          setJobId(null);
          if (next.status === "done") {
            setMessage("Library move completed. Your generated work is now stored in the new location.");
          } else if (next.status === "cancelled" || next.status === "interrupted") {
            setMessage("The original Library remains available. Resume the staged move or roll it back when you are ready.");
          } else {
            setError(next.error ?? "The Library move needs attention before it can continue.");
          }
          return;
        }

        timer = window.setTimeout(() => void poll(), MOVE_POLL_INTERVAL_MS);
      } catch (cause) {
        if (stopped) return;
        setJobId(null);
        setError(cause instanceof Error ? cause.message : "couldn't check the Jinx Library move");
      }
    };

    void poll();
    return () => {
      stopped = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [client, jobId, refresh]);

  const storageMove = storage?.move ?? jobStatus?.move ?? null;
  const targetRoot = pathForMove(storage, destination ?? "");
  const actions = libraryMoveActionAvailability(storageMove, jobStatus?.status ?? null, jobId !== null);
  const nativePickerAvailable = nativeFolderPicker() !== null;
  const desktopStorage = storage?.mode === "desktop";
  const progress = jobStatus?.progress == null ? null : Math.max(0, Math.min(100, jobStatus.progress * 100));
  const moveStatus = libraryMoveStatusLabel(jobStatus?.status ?? null, storageMove);

  async function validateDestination(path = targetRoot): Promise<JinxLibraryValidation | null> {
    const trimmed = path.trim();
    if (!trimmed) {
      setDestinationValidation(null);
      setError("Choose a destination folder first.");
      return null;
    }
    setPendingAction("validate");
    setError(null);
    setMessage(null);
    try {
      const next = await client.storage.validate(trimmed);
      setDestinationValidation(next);
      if (next.valid) {
        setMessage(next.status === "ready" ? "This is an existing Jinx Library. Choose an empty folder for a new move." : next.detail);
      } else {
        setError(next.detail);
      }
      return next;
    } catch (cause) {
      setDestinationValidation(null);
      setError(cause instanceof Error ? cause.message : "couldn't validate that Library folder");
      return null;
    } finally {
      setPendingAction(null);
    }
  }

  async function chooseDestination() {
    const picker = nativeFolderPicker();
    if (!picker) {
      setError("The native folder picker is unavailable. Enter the folder path manually.");
      return;
    }
    setPendingAction("choose");
    setError(null);
    setMessage(null);
    try {
      const selected = await picker();
      if (!selected) return;
      setDestination(selected);
      setDestinationValidation(null);
      await validateDestination(selected);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't choose a Library folder");
    } finally {
      setPendingAction(null);
    }
  }

  async function launchMove(mode: "move" | "resume") {
    const target = targetRoot.trim();
    if (!target) {
      setError("Choose a destination folder first.");
      return;
    }
    setPendingAction(mode);
    setError(null);
    setMessage(null);
    try {
      const validation = await client.storage.validate(target);
      setDestinationValidation(validation);
      if (!validation.valid || (mode === "move" && validation.status === "ready")) {
        setError(
          validation.valid && validation.status === "ready"
            ? "This destination is already a Jinx Library. Choose an empty folder."
            : validation.detail,
        );
        return;
      }
      const result = mode === "move" ? await client.storage.move(target) : await client.storage.resume(target);
      setJobStatus(null);
      setJobId(result.job_id);
      setMessage(mode === "move" ? "The Library is being copied and verified before the location switches." : "The staged Library move is continuing from its durable journal.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : mode === "move" ? "couldn't move the Jinx Library" : "couldn't resume the Jinx Library move");
    } finally {
      setPendingAction(null);
    }
  }

  async function cancelMove() {
    if (!jobId) return;
    setPendingAction("cancel");
    setError(null);
    try {
      const result = await client.storage.cancelMove(jobId);
      if (result.ok) {
        setMessage("Cancellation requested. The original Library remains untouched until a verified switch.");
      } else {
        setMessage("The move is no longer active. Refreshing its durable status…");
        setJobId(null);
        await refresh();
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't cancel the Jinx Library move");
    } finally {
      setPendingAction(null);
    }
  }

  async function rollbackMove() {
    setPendingAction("rollback");
    setError(null);
    setMessage(null);
    try {
      await client.storage.rollbackMove();
      setJobStatus(null);
      setDestinationValidation(null);
      setMessage("The staged Library copy was rolled back. Your original location remains in place.");
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't roll back the Jinx Library move");
    } finally {
      setPendingAction(null);
    }
  }

  return (
    <section aria-labelledby="library-storage-heading" className="mt-8 space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-[0.15em] text-muted-foreground">Jinx Library</p>
          <h3 id="library-storage-heading" className="mt-1 text-lg font-semibold tracking-[-0.02em]">Keep generated work where you choose.</h3>
          <p className="mt-1 max-w-3xl text-sm leading-relaxed text-muted-foreground">
            The Library owns generated media and portable metadata. Model weights, managed runtimes, credentials, and conversations stay separate.
          </p>
        </div>
        <Badge variant={desktopStorage ? "secondary" : "outline"} className="gap-1.5 font-mono text-xs">
          <HardDrive className="size-3.5" aria-hidden="true" /> {storage?.mode === "self-hosted" ? "self-hosted" : "desktop"}
        </Badge>
      </div>

      {loading && !storage ? <p role="status" className="text-sm text-muted-foreground">Reading local Library status…</p> : null}
      {error ? (
        <div className="flex items-start gap-2 rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-3 text-sm text-destructive" role="alert">
          <CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span className="min-w-0 flex-1">{error}</span>
          <Button type="button" variant="ghost" size="sm" className="-my-1 h-8 shrink-0" onClick={() => void refresh()} disabled={pendingAction !== null}>
            <RefreshCw className="size-3.5" aria-hidden="true" /> Retry
          </Button>
        </div>
      ) : null}
      {message ? <p role="status" className="rounded-lg border bg-muted/40 px-3 py-2.5 text-sm text-muted-foreground">{message}</p> : null}

      <div className="divide-y rounded-xl border">
        <div className="flex flex-col gap-2 px-5 py-5 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <h4 className="text-sm font-semibold">Current location</h4>
            <p className="mt-1 break-all font-mono text-xs text-muted-foreground">{currentLocation(storage)}</p>
            <p className="mt-2 max-w-2xl text-xs leading-relaxed text-muted-foreground">
              {storage?.mode === "self-hosted"
                ? "The self-hosted deployment keeps its storage path under its own configuration. Change it there when you manage the deployment."
                : storage?.configured
                  ? storage.validation?.detail ?? "The selected Library is active."
                  : "No Library is selected yet. Choose a destination below before creating desktop-generated media."}
            </p>
          </div>
          <Badge variant={storage?.configured ? "secondary" : "outline"} className="w-fit shrink-0 font-mono text-xs">
            {storage?.configured ? "configured" : "not configured"}
          </Badge>
        </div>
        <div className="grid gap-4 px-5 py-5 sm:grid-cols-3">
          <div>
            <p className="text-xs font-medium text-muted-foreground">Known archive</p>
            <p className="mt-1 text-sm font-semibold">{formatLibraryBytes(storage?.media_bytes)}</p>
            <p className="mt-1 text-xs text-muted-foreground">{formatCount((storage?.image_count ?? 0) + (storage?.video_count ?? 0), "media file")}</p>
          </div>
          <div>
            <p className="text-xs font-medium text-muted-foreground">Images</p>
            <p className="mt-1 text-sm font-semibold">{formatCount(storage?.image_count ?? 0, "file")}</p>
            <p className="mt-1 text-xs text-muted-foreground">Portable archive media</p>
          </div>
          <div>
            <p className="text-xs font-medium text-muted-foreground">Free space here</p>
            <p className="mt-1 text-sm font-semibold">{storage?.free_bytes == null ? "Not reported" : formatLibraryBytes(storage.free_bytes)}</p>
            <p className="mt-1 text-xs text-muted-foreground">The destination is checked again before moving.</p>
          </div>
        </div>
        {storage?.validation ? (
          <div className="flex items-start gap-3 px-5 py-4">
            {storage.validation.valid ? <Check className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" /> : <CircleAlert className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />}
            <div className="min-w-0">
              <p className="text-sm font-medium">Library validation</p>
              <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{storage.validation.detail}</p>
            </div>
          </div>
        ) : null}
      </div>

      {desktopStorage ? (
        <div className="space-y-5 border-t pt-5">
          <div>
            <h4 className="text-sm font-semibold">Choose a new destination</h4>
            <p className="mt-1 max-w-3xl text-sm leading-relaxed text-muted-foreground">
              Jinx copies and verifies the known archive files, then switches the Library pointer. It does not make the entire move atomic; before that switch, your original files remain in place.
            </p>
          </div>
          <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
            <div className="min-w-0 flex-1 space-y-2">
              <Label htmlFor="library-destination">Destination folder</Label>
              <div className="flex gap-2">
                <Input
                  id="library-destination"
                  value={targetRoot}
                  onChange={(event) => {
                    setDestination(event.target.value);
                    setDestinationValidation(null);
                    setError(null);
                    setMessage(null);
                  }}
                  placeholder={nativePickerAvailable ? "Choose a folder…" : isDesktop ? "C:\\Users\\you\\Jinx Library" : "/path/to/jinx-library"}
                  readOnly={nativePickerAvailable}
                  spellCheck={false}
                  disabled={pendingAction !== null || jobId !== null}
                />
                {nativePickerAvailable ? (
                  <Button type="button" variant="outline" className="shrink-0" onClick={() => void chooseDestination()} disabled={pendingAction !== null || jobId !== null} aria-label="Choose Library folder">
                    <FolderOpen aria-hidden="true" /> <span className="sr-only">Choose folder</span>
                  </Button>
                ) : null}
              </div>
              {!nativePickerAvailable ? <p className="text-xs text-muted-foreground">Browser fallback: enter an absolute folder path, then validate it.</p> : null}
            </div>
            <Button type="button" variant="outline" onClick={() => void validateDestination()} disabled={pendingAction !== null || jobId !== null || !targetRoot.trim()}>
              {pendingAction === "validate" ? <LoaderCircle className="animate-spin" aria-hidden="true" /> : <ShieldCheck aria-hidden="true" />} Check destination
            </Button>
          </div>

          {destinationValidation ? (
            <div className="flex items-start gap-3 rounded-lg border px-3 py-3">
              {destinationValidation.valid ? <Check className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" /> : <CircleAlert className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />}
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <p className="text-sm font-medium">Destination preflight</p>
                  <Badge variant={validationBadge(destinationValidation).variant} className="font-mono text-[10px]">{validationBadge(destinationValidation).label}</Badge>
                </div>
                <p className="mt-1 break-words text-xs leading-relaxed text-muted-foreground">{destinationValidation.detail}</p>
              </div>
            </div>
          ) : null}

          <div className="grid gap-3 rounded-lg border bg-muted/20 px-4 py-4 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center">
            <div>
              <p className="text-sm font-medium">What will move</p>
              <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                Up to {formatLibraryBytes(storage?.media_bytes)} of known generated media plus portable metadata. Model weights, managed runtimes, credentials, and the SQLite settings database are not part of this move.
              </p>
            </div>
            <Button type="button" onClick={() => void launchMove("move")} disabled={pendingAction !== null || jobId !== null || !canStartLibraryMove(destinationValidation)}>
              {pendingAction === "move" ? <LoaderCircle className="animate-spin" aria-hidden="true" /> : <FolderOpen aria-hidden="true" />} Move Library
            </Button>
          </div>
        </div>
      ) : (
        <div className="flex items-start gap-3 border-t px-1 pt-5">
          <HardDrive className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <p className="text-sm leading-relaxed text-muted-foreground">{isDesktop ? "The desktop Library destination is unavailable until the local runtime reports its storage state." : "Storage selection belongs to the desktop edition. This self-hosted browser keeps the deployment-managed location."}</p>
        </div>
      )}

      {jobStatus || storageMove?.status !== "idle" ? (
        <div className="space-y-4 border-t pt-5" aria-live="polite">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <p className="text-xs font-medium uppercase tracking-[0.12em] text-muted-foreground">Durable move status</p>
              <h4 className="mt-1 text-sm font-semibold">{moveStatus}</h4>
              <p className="mt-1 break-all text-xs text-muted-foreground">{storageMove?.target_root ?? (targetRoot || "Destination pending")}</p>
            </div>
            <Badge variant={moveStatusTone(jobStatus?.status ?? storageMove?.status ?? "idle")} className="font-mono text-xs">{moveStatus}</Badge>
          </div>
          {jobStatus && jobId ? (
            <>
              <Progress value={progress ?? undefined} aria-label="Jinx Library move progress" />
              <div className="flex flex-wrap items-center justify-between gap-3 text-xs text-muted-foreground">
                <span>{jobStatus.status_text ?? (progress == null ? "Working…" : `${Math.round(progress)}% complete`)}</span>
                {progress != null ? <span className="font-mono">{Math.round(progress)}%</span> : <span>Progress pending</span>}
              </div>
            </>
          ) : null}
          {jobStatus?.error ? <p className="text-sm text-destructive" role="alert">{jobStatus.error}</p> : null}
          <p className="text-xs leading-relaxed text-muted-foreground">The move journal survives a restart. Cancellation before the verified switch leaves the original Library untouched.</p>
          <div className="flex flex-wrap gap-2">
            {actions.canCancel ? <Button type="button" variant="ghost" size="sm" onClick={() => void cancelMove()} disabled={pendingAction !== null}><X aria-hidden="true" /> Cancel move</Button> : null}
            {actions.canResume ? <Button type="button" variant="outline" size="sm" onClick={() => void launchMove("resume")} disabled={pendingAction !== null || !targetRoot.trim()}><RefreshCw aria-hidden="true" /> Resume move</Button> : null}
            {actions.canRollback ? <Button type="button" variant="ghost" size="sm" onClick={() => void rollbackMove()} disabled={pendingAction !== null}><RotateCcw aria-hidden="true" /> Roll back staged copy</Button> : null}
          </div>
        </div>
      ) : null}

      {jobStatus?.status === "done" ? (
        <div className="flex items-start gap-3 rounded-lg border bg-muted/20 px-3 py-3 text-sm text-muted-foreground">
          <Check className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span>The Library pointer now targets the verified destination. Exported files remain copies and do not alter this source.</span>
        </div>
      ) : null}
    </section>
  );
}
