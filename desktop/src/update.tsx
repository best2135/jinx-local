import { useCallback, useEffect, useMemo, useState } from "react";
import { Check, Download, LoaderCircle, RefreshCw, RotateCcw, ShieldAlert } from "lucide-react";

export interface UpdateStatus {
  phase: string;
  channel: "stable" | "beta";
  betaOptIn: boolean;
  currentAppVersion: string;
  currentRuntimeManifestVersion: string;
  currentCatalogVersion: string;
  dbSchemaVersion: number;
  indexId: string | null;
  lastChecked: string | null;
  entryId: string | null;
  appVersion: string | null;
  releaseSetId: string | null;
  action: string | null;
  mandatory: boolean;
  requiresRestart: boolean;
  totalBytes: number;
  downloadedBytes: number;
  pendingApply: boolean;
  canRollback: boolean;
  productionTrustReady: boolean;
  error: string | null;
}

interface UpdatePlan {
  action: "download" | "wait-for-restart" | "snapshot-required" | "refuse" | "rollback" | string;
  reason: string;
  channel: string;
  entryId: string | null;
  appVersion: string | null;
  releaseSetId: string | null;
  mandatory: boolean;
  requiresRestart: boolean;
}

interface TauriWindow {
  __TAURI__?: {
    core?: {
      invoke<T>(command: string, args?: Record<string, unknown>): Promise<T>;
    };
  };
}

function bridge(): TauriWindow["__TAURI__"] {
  return (window as unknown as TauriWindow).__TAURI__;
}

function invoke<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  const tauri = bridge();
  if (!tauri?.core?.invoke) {
    return Promise.reject(new Error("Updates are available from the Jinx desktop app."));
  }
  return tauri.core.invoke<T>(command, args);
}

function formatBytes(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let amount = value;
  let unit = 0;
  while (amount >= 1024 && unit < units.length - 1) {
    amount /= 1024;
    unit += 1;
  }
  return (amount >= 10 || unit === 0 ? amount.toFixed(0) : amount.toFixed(1)) + " " + units[unit];
}

function phaseCopy(status: UpdateStatus | null): string {
  if (!status) return "Checking the signed update channel.";
  if (status.pendingApply || status.phase === "restart-required") return "Ready to install after you restart Jinx.";
  if (status.phase === "staging") return "Downloading one compatible release set.";
  if (status.phase === "staged") return "Verified and ready for restart.";
  if (status.phase === "up-to-date") return "Jinx is up to date on this channel.";
  if (status.phase === "available") return status.action === "wait-for-restart" ? "Waiting for active work to finish." : "A compatible update is available.";
  return "Updates are checked only when you ask.";
}

export function UpdateSurface() {
  const [status, setStatus] = useState<UpdateStatus | null>(null);
  const [plan, setPlan] = useState<UpdatePlan | null>(null);
  const [busy, setBusy] = useState<"check" | "stage" | "apply" | "rollback" | "channel" | "cancel" | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const next = await invoke<UpdateStatus>("update_status");
      setStatus(next);
      return next;
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "The update status is unavailable.");
      return null;
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void refresh();
    }, 0);
    return () => window.clearTimeout(timer);
  }, [refresh]);

  useEffect(() => {
    if (status?.phase !== "staging") return;
    const timer = window.setInterval(() => {
      void refresh();
    }, 1500);
    return () => window.clearInterval(timer);
  }, [refresh, status?.phase]);

  const run = useCallback(async (action: Exclude<typeof busy, null>, operation: () => Promise<unknown>) => {
    setBusy(action);
    setError(null);
    try {
      await operation();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "The update operation failed.");
    } finally {
      setBusy(null);
      await refresh();
    }
  }, [refresh]);

  const check = useCallback(() => run("check", async () => {
    const next = await invoke<UpdateStatus>("update_check");
    setStatus(next);
    const nextPlan = await invoke<UpdatePlan>("update_plan");
    setPlan(nextPlan);
    setStatus((current) => current ? { ...current, action: nextPlan.action, entryId: nextPlan.entryId, appVersion: nextPlan.appVersion, releaseSetId: nextPlan.releaseSetId, mandatory: nextPlan.mandatory, requiresRestart: nextPlan.requiresRestart } : current);
  }), [run]);

  const setChannel = useCallback((channel: "stable" | "beta") => run("channel", async () => {
    const next = await invoke<UpdateStatus>("update_set_channel", { request: { channel, confirm: true } });
    setStatus(next);
    setPlan(null);
  }), [run]);

  const stage = useCallback(() => run("stage", async () => {
    await invoke("update_stage");
  }), [run]);

  const cancel = useCallback(() => run("cancel", async () => {
    await invoke("update_cancel");
  }), [run]);

  const apply = useCallback(() => run("apply", async () => {
    await invoke("update_apply_on_restart");
  }), [run]);

  const rollback = useCallback(() => run("rollback", async () => {
    if (!status?.entryId) throw new Error("No rollback release is recorded.");
    const nextPlan = await invoke<UpdatePlan>("update_rollback", { request: { entryId: status.entryId } });
    setPlan(nextPlan);
  }), [run, status]);

  const progress = useMemo(() => {
    if (!status || status.totalBytes <= 0) return 0;
    return Math.max(0, Math.min(100, (status.downloadedBytes / status.totalBytes) * 100));
  }, [status]);

  return (
    <section className="update-surface" aria-labelledby="update-heading">
      <div className="update-heading">
        <div>
          <p className="eyebrow">Desktop updates</p>
          <h2 id="update-heading">Keep Jinx current.</h2>
          <p>{phaseCopy(status)}</p>
        </div>
        <ShieldAlert size={22} aria-hidden="true" />
      </div>
      <div className="update-controls">
        <label>
          <span>Channel</span>
          <select
            value={status?.channel ?? "stable"}
            disabled={busy !== null}
            onChange={(event) => void setChannel(event.target.value as "stable" | "beta")}
          >
            <option value="stable">Stable</option>
            <option value="beta">Beta (opt-in)</option>
          </select>
        </label>
        <button className="secondary-button" type="button" disabled={busy !== null} onClick={() => void check()}>
          <RefreshCw size={15} className={busy === "check" ? "spin" : undefined} /> Check
        </button>
      </div>
      {status?.productionTrustReady === false ? (
        <p className="update-warning"><ShieldAlert size={15} /> Production update signing keys are not configured yet; release publishing remains blocked.</p>
      ) : null}
      {error || status?.error ? <p className="update-error" role="alert">{error ?? status?.error}</p> : null}
      {status?.phase === "staging" ? (
        <div className="update-progress" role="status" aria-live="polite">
          <div className="progress-track"><span style={{ width: progress + "%" }} /></div>
          <small>{formatBytes(status.downloadedBytes)} of {formatBytes(status.totalBytes)} verified</small>
        </div>
      ) : null}
      {plan?.reason === "active-work" || status?.action === "wait-for-restart" ? (
        <p className="update-muted">Active jobs or transfers are still running. The update will wait at the restart boundary.</p>
      ) : null}
      <div className="update-actions">
        {status?.phase === "staging" ? (
          <button className="quiet-button" type="button" disabled={busy !== null} onClick={() => void cancel()}>
            {busy === "cancel" ? <LoaderCircle size={15} className="spin" /> : "Pause"}
          </button>
        ) : null}
        {status?.action === "download" && status.phase !== "staging" && status.phase !== "staged" ? (
          <button className="primary-button" type="button" disabled={busy !== null} onClick={() => void stage()}>
            {busy === "stage" ? <LoaderCircle size={15} className="spin" /> : <Download size={15} />} Stage update
          </button>
        ) : null}
        {status?.phase === "staged" || status?.phase === "restart-required" ? (
          <button className="primary-button" type="button" disabled={busy !== null} onClick={() => void apply()}>
            {busy === "apply" ? <LoaderCircle size={15} className="spin" /> : <Check size={15} />} Apply on restart
          </button>
        ) : null}
        {status?.canRollback && status.entryId ? (
          <button className="quiet-button" type="button" disabled={busy !== null} onClick={() => void rollback()}>
            {busy === "rollback" ? <LoaderCircle size={15} className="spin" /> : <RotateCcw size={15} />} Roll back
          </button>
        ) : null}
      </div>
      <small className="update-meta">
        {status ? "Current " + status.currentAppVersion + " · " + (status.channel[0].toUpperCase() + status.channel.slice(1)) : "No signed channel checked yet."}
        {status?.lastChecked ? " · Checked " + new Date(Number(status.lastChecked) * 1000).toLocaleString() : ""}
      </small>
    </section>
  );
}
