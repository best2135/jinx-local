"use client";

import {
  Check,
  CircleAlert,
  CirclePause,
  Download,
  LoaderCircle,
  Pause,
  RefreshCw,
  RotateCcw,
  Trash2,
  X,
} from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import type { JinxDownloadQueueJob, JinxDownloadQueueSnapshot } from "@/lib/jinx-client/types";
import type { JinxClient } from "@/lib/jinx-client/port";

const POLL_INTERVAL_MS = 1500;

const EMPTY_QUEUE: JinxDownloadQueueSnapshot = {
  jobs: [],
  active_job_count: 0,
  active_transfer_count: 0,
};

export interface DownloadsActivity {
  activeJobs: number;
  activeTransfers: number;
}

interface DownloadsQueueContextValue {
  snapshot: JinxDownloadQueueSnapshot;
  loading: boolean;
  error: string | null;
  refresh(): Promise<void>;
  pause(jobId: string): Promise<void>;
  resume(jobId: string): Promise<void>;
  cancel(jobId: string): Promise<void>;
  retry(jobId: string): Promise<void>;
  remove(jobId: string): Promise<void>;
}

const DownloadsQueueContext = createContext<DownloadsQueueContextValue | null>(null);

export function useDownloadsQueue(): DownloadsQueueContextValue {
  const value = useContext(DownloadsQueueContext);
  if (!value) throw new Error("useDownloadsQueue must be used inside DownloadsProvider");
  return value;
}

export function DownloadsProvider({
  client,
  onActivityChange,
  children,
}: {
  client: JinxClient;
  onActivityChange?: (activity: DownloadsActivity) => void;
  children: ReactNode;
}) {
  const activeClient = client;
  const [snapshot, setSnapshot] = useState(EMPTY_QUEUE);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const next = await activeClient.downloads.list();
      setSnapshot(next);
      setError(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't load downloads");
    } finally {
      setLoading(false);
    }
  }, [activeClient]);

  useEffect(() => {
    let stopped = false;
    const poll = async () => {
      if (stopped) return;
      await refresh();
    };
    void poll();
    const timer = window.setInterval(() => void poll(), POLL_INTERVAL_MS);
    return () => {
      stopped = true;
      window.clearInterval(timer);
      onActivityChange?.({ activeJobs: 0, activeTransfers: 0 });
    };
  }, [onActivityChange, refresh]);

  useEffect(() => {
    onActivityChange?.({
      activeJobs: snapshot.active_job_count,
      activeTransfers: snapshot.active_transfer_count,
    });
  }, [onActivityChange, snapshot.active_job_count, snapshot.active_transfer_count]);

  const runAction = useCallback(async (action: keyof Pick<DownloadsQueueContextValue, "pause" | "resume" | "cancel" | "retry" | "remove">, jobId: string) => {
    await activeClient.downloads[action](jobId);
    await refresh();
  }, [activeClient, refresh]);

  const value = useMemo<DownloadsQueueContextValue>(() => ({
    snapshot,
    loading,
    error,
    refresh,
    pause: (jobId) => runAction("pause", jobId),
    resume: (jobId) => runAction("resume", jobId),
    cancel: (jobId) => runAction("cancel", jobId),
    retry: (jobId) => runAction("retry", jobId),
    remove: (jobId) => runAction("remove", jobId),
  }), [error, loading, refresh, runAction, snapshot]);

  return <DownloadsQueueContext.Provider value={value}>{children}</DownloadsQueueContext.Provider>;
}

function formatBytes(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value) || value <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let amount = value;
  let index = 0;
  while (amount >= 1024 && index < units.length - 1) {
    amount /= 1024;
    index += 1;
  }
  return `${amount >= 10 || index === 0 ? amount.toFixed(0) : amount.toFixed(1)} ${units[index]}`;
}

function formatSpeed(value: number | null): string {
  return value && value > 0 ? `${formatBytes(value)}/s` : "speed pending";
}

function formatEta(value: number | null): string {
  if (value == null || !Number.isFinite(value) || value < 0) return "time remaining pending";
  const seconds = Math.round(value);
  if (seconds < 60) return `${seconds}s remaining`;
  const minutes = Math.floor(seconds / 60);
  return `${minutes}m ${seconds % 60}s remaining`;
}

function statusLabel(status: JinxDownloadQueueJob["status"]): string {
  return status[0].toUpperCase() + status.slice(1);
}

function StatusIcon({ status }: { status: JinxDownloadQueueJob["status"] }) {
  if (status === "done") return <Check className="size-4" aria-hidden="true" />;
  if (status === "error") return <CircleAlert className="size-4" aria-hidden="true" />;
  if (status === "paused") return <CirclePause className="size-4" aria-hidden="true" />;
  if (status === "cancelled" || status === "interrupted") return <X className="size-4" aria-hidden="true" />;
  return <Download className="size-4" aria-hidden="true" />;
}

function QueueRow({ job }: { job: JinxDownloadQueueJob }) {
  const { pause, resume, cancel, retry, remove } = useDownloadsQueue();
  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const progress = job.progress == null
    ? job.bytes_total && job.bytes_total > 0 ? (job.bytes_done / job.bytes_total) * 100 : 0
    : Math.max(0, Math.min(100, job.progress * 100));

  const act = async (name: string, operation: () => Promise<void>) => {
    setBusy(name);
    setActionError(null);
    try {
      await operation();
    } catch (cause) {
      setActionError(cause instanceof Error ? cause.message : "download action failed");
    } finally {
      setBusy(null);
    }
  };

  return (
    <li className="border-b py-4 last:border-b-0">
      <div className="flex items-start gap-3">
        <span className={`mt-0.5 grid size-8 shrink-0 place-items-center rounded-md border ${job.status === "error" ? "text-destructive" : "text-muted-foreground"}`}>
          {busy ? <LoaderCircle className="size-4 animate-spin" aria-hidden="true" /> : <StatusIcon status={job.status} />}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
            <div className="min-w-0"><h3 className="truncate text-sm font-medium">{job.display_name}</h3><p className="text-xs text-muted-foreground">{job.kind.replaceAll("_", " ")} · {statusLabel(job.status)}</p></div>
            <span className="font-mono text-xs text-muted-foreground">{job.bytes_total == null ? `${Math.round(progress)}%` : `${formatBytes(job.bytes_done)} / ${formatBytes(job.bytes_total)}`}</span>
          </div>
          <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-muted" role="progressbar" aria-label={`${job.display_name} progress`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(progress)}><span className="block h-full rounded-full bg-primary transition-[width]" style={{ width: `${progress}%` }} /></div>
          <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
            {job.source ? <span>Source: {job.source}</span> : null}
            {job.license ? <span>License: {job.license}</span> : null}
            {job.status === "running" ? <span>{formatSpeed(job.speed_bps)} · {formatEta(job.eta_seconds)}</span> : null}
            {job.status_text ? <span>{job.status_text}</span> : null}
          </div>
          {job.error ? <p className="mt-2 text-xs text-destructive" role="alert">{job.error}</p> : null}
          {actionError ? <p className="mt-2 text-xs text-destructive" role="alert">{actionError}</p> : null}
          <div className="mt-3 flex flex-wrap gap-2">
            {job.can_pause ? <Button type="button" variant="outline" size="sm" className="h-9" disabled={busy !== null} onClick={() => void act("pause", () => pause(job.id))}><Pause className="size-3.5" /> Pause</Button> : null}
            {job.can_resume ? <Button type="button" variant="outline" size="sm" className="h-9" disabled={busy !== null} onClick={() => void act("resume", () => resume(job.id))}><RefreshCw className="size-3.5" /> Resume</Button> : null}
            {job.can_retry ? <Button type="button" variant="outline" size="sm" className="h-9" disabled={busy !== null} onClick={() => void act("retry", () => retry(job.id))}><RotateCcw className="size-3.5" /> Retry</Button> : null}
            {job.can_cancel ? <Button type="button" variant="ghost" size="sm" className="h-9" disabled={busy !== null} onClick={() => void act("cancel", () => cancel(job.id))}>Cancel</Button> : null}
            {job.can_remove ? <Button type="button" variant="ghost" size="sm" className="h-9" disabled={busy !== null} onClick={() => void act("remove", () => remove(job.id))}><Trash2 className="size-3.5" /> Remove</Button> : null}
          </div>
        </div>
      </div>
    </li>
  );
}

export function DownloadsWorkspace() {
  const { snapshot, loading, error, refresh } = useDownloadsQueue();

  return (
    <div className="mx-auto w-full max-w-[920px] px-4 py-8 sm:px-6 lg:px-8">
      <header className="flex flex-wrap items-start justify-between gap-4 border-b pb-5">
        <div><p className="text-xs font-medium uppercase tracking-[0.14em] text-muted-foreground">Download queue</p><h1 className="mt-2 text-2xl font-semibold tracking-[-0.03em]">Keep work moving.</h1><p className="mt-2 max-w-[38rem] text-sm leading-6 text-muted-foreground">Runtime, model, and Library transfers stay here while you move between workspaces.</p></div>
        <Button type="button" variant="outline" size="sm" className="h-10" onClick={() => void refresh()} disabled={loading}><RefreshCw className={loading ? "size-4 animate-spin" : "size-4"} /> Refresh</Button>
      </header>
      <div className="flex flex-wrap gap-x-5 gap-y-2 border-b py-3 text-xs text-muted-foreground"><span><strong className="font-medium text-foreground">{snapshot.active_transfer_count}</strong> active transfers</span><span><strong className="font-medium text-foreground">{snapshot.jobs.filter((job) => job.status === "queued").length}</strong> queued</span><span>Progress is saved locally</span></div>
      {error ? <div className="mt-5 flex items-start gap-2 border border-destructive/30 bg-destructive/5 px-3 py-3 text-sm text-destructive" role="alert"><CircleAlert className="mt-0.5 size-4 shrink-0" />{error}</div> : null}
      {loading && !snapshot.jobs.length ? <div className="flex min-h-[14rem] items-center justify-center text-sm text-muted-foreground" role="status"><LoaderCircle className="mr-2 size-4 animate-spin" />Reading local queue…</div> : null}
      {!loading && !snapshot.jobs.length && !error ? <div className="flex min-h-[14rem] flex-col items-center justify-center text-center"><span className="grid size-10 place-items-center rounded-full border text-muted-foreground"><Check className="size-5" /></span><h2 className="mt-3 text-sm font-medium">No transfers in the queue.</h2><p className="mt-1 max-w-[28rem] text-sm text-muted-foreground">Downloads from Model Library and resumable setup work will appear here.</p></div> : null}
      {snapshot.jobs.length ? <ul className="mt-2" aria-label="Downloads">{snapshot.jobs.map((job) => <QueueRow key={job.id} job={job} />)}</ul> : null}
    </div>
  );
}
