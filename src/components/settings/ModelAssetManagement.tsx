"use client";

import { FolderOpen, RefreshCw, RotateCcw, Trash2, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { useJinxClient } from "@/components/JinxClientProvider";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import type {
  JinxModelAsset,
  JinxModelAssetKind,
  JinxModelAssetMoveStatus,
  JinxModelAssetRemovalPreview,
} from "@/lib/jinx-client/types";
import { cn } from "@/lib/utils";

type NativeFolderPickerWindow = Window & {
  __JINX_NATIVE_FILE_DIALOGS__?: {
    pickFolder?: () => Promise<string | null>;
  };
};

function nativeFolderPicker() {
  if (typeof window === "undefined") return null;
  const picker = (window as NativeFolderPickerWindow).__JINX_NATIVE_FILE_DIALOGS__?.pickFolder;
  return typeof picker === "function" ? picker : null;
}

function formatSize(bytes: number) {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}

function kindLabel(kind: JinxModelAssetKind | "chat") {
  return kind === "chat" ? "Chat" : kind === "lora" ? "LoRA" : kind === "image" ? "Image" : "Video";
}

/**
 * Model assets are deliberately managed in one calm inventory surface. The
 * The desktop shell supplies a native folder-picker bridge. The browser route
 * keeps an explicit path field because it cannot ask the host for a path.
 */
export function ModelAssetManagement() {
  const client = useJinxClient();
  const [assets, setAssets] = useState<JinxModelAsset[]>([]);
  const [kind, setKind] = useState<JinxModelAssetKind>("image");
  const [folder, setFolder] = useState("");
  const [targetRoot, setTargetRoot] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [preview, setPreview] = useState<JinxModelAssetRemovalPreview | null>(null);
  const [deleteFiles, setDeleteFiles] = useState(false);
  const [moveJobId, setMoveJobId] = useState<string | null>(null);
  const [moveStatus, setMoveStatus] = useState<JinxModelAssetMoveStatus | null>(null);
  const [moveAction, setMoveAction] = useState<"cancel" | "resume" | "rollback" | null>(null);
  const movePollInFlight = useRef(false);
  const [loading, setLoading] = useState(true);
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const nativePickerAvailable = nativeFolderPicker() !== null;

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      const result = await client.modelAssets.list();
      setAssets(result.assets);
      setError(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Model Library assets are unavailable");
    } finally {
      setLoading(false);
    }
  }, [client]);

  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      void reload();
    });
    return () => window.cancelAnimationFrame(frame);
  }, [reload]);

  useEffect(() => {
    let cancelled = false;
    // A move is represented by a durable queue job, so a restart can restore
    // the controls from the queue even though React state was discarded.
    void client.downloads.list().then((queue) => {
      if (cancelled) return;
      const moveJob = queue.jobs
        .filter((job) => job.kind === "model_asset_move")
        .sort((left, right) => right.updated_at.localeCompare(left.updated_at))[0];
      if (moveJob) setMoveJobId(moveJob.id);
    }).catch(() => {
      // The asset inventory remains useful when the queue is temporarily
      // unavailable; the next explicit move will establish a fresh job.
    });
    return () => {
      cancelled = true;
    };
  }, [client]);

  useEffect(() => {
    if (!moveJobId) return;
    let stopped = false;
    const poll = async () => {
      if (stopped || movePollInFlight.current) return;
      movePollInFlight.current = true;
      try {
        const status = await client.modelAssets.getMoveStatus(moveJobId);
        if (stopped) return;
        setMoveStatus(status);
        if (status.move.asset_id) setSelectedId(status.move.asset_id);
        if (status.status === "done") {
          setMessage("Model folder moved. The original files remain available for rollback.");
          void reload();
        } else if (["error", "cancelled", "interrupted"].includes(status.status) && status.error) {
          setError(status.error);
        }
      } catch (cause) {
        if (!stopped) setError(cause instanceof Error ? cause.message : "couldn't check model move");
      } finally {
        movePollInFlight.current = false;
      }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 1000);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [client, moveJobId, reload]);

  async function importFolder() {
    if (!folder.trim()) {
      setError("Choose a model folder first.");
      return;
    }
    setPending(true);
    setError(null);
    setMessage(null);
    try {
      const result = await client.modelAssets.importFolder(folder.trim(), kind);
      setAssets((current) => {
        const byId = new Map(current.map((asset) => [asset.id, asset]));
        result.assets.forEach((asset) => byId.set(asset.id, asset));
        return [...byId.values()].sort((a, b) => a.label.localeCompare(b.label));
      });
      setMessage(result.duplicates.length
        ? `Scanned ${result.files_scanned} files; ${result.duplicates.length} duplicate${result.duplicates.length === 1 ? "" : "s"} already tracked.`
        : `Imported ${result.assets.length} ${kindLabel(kind).toLowerCase()} asset${result.assets.length === 1 ? "" : "s"}. Files were reused in place.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't import that model folder");
    } finally {
      setPending(false);
    }
  }

  async function chooseFolder() {
    const picker = nativeFolderPicker();
    if (!picker) {
      setError("The native folder picker is unavailable. Enter the folder path manually.");
      return;
    }
    setPending(true);
    setError(null);
    setMessage(null);
    try {
      const selected = await picker();
      if (selected) {
        setFolder(selected);
        setMessage("Folder selected. Scan it to review compatible assets.");
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't choose a model folder");
    } finally {
      setPending(false);
    }
  }

  async function inspect(asset: JinxModelAsset) {
    setSelectedId(asset.id);
    setPreview(null);
    setDeleteFiles(false);
    setError(null);
    try {
      setPreview(await client.modelAssets.removalPreview(asset.id));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't inspect model removal");
    }
  }

  async function remove() {
    if (!preview?.can_remove) return;
    setPending(true);
    setError(null);
    try {
      await client.modelAssets.remove(preview.asset.id, { confirm: true, deleteFiles });
      setAssets((current) => current.filter((asset) => asset.id !== preview.asset.id));
      setSelectedId(null);
      setPreview(null);
      setMessage(deleteFiles ? "Asset and its owned files were removed." : "Asset removed from the inventory; connected files were kept.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't remove that model asset");
    } finally {
      setPending(false);
    }
  }

  async function move() {
    if (!selectedId || !targetRoot.trim()) {
      setError("Choose an asset and a target folder first.");
      return;
    }
    setPending(true);
    setError(null);
    try {
      const result = await client.modelAssets.move(selectedId, targetRoot.trim());
      setMoveJobId(result.job_id);
      setMoveStatus(null);
      setMessage("Copying and verifying model files before switching the inventory…");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't move that model asset");
    } finally {
      setPending(false);
    }
  }

  async function cancelMove() {
    if (!moveJobId) return;
    setMoveAction("cancel");
    setError(null);
    try {
      await client.modelAssets.cancelMove(moveJobId);
      setMessage("Move cancellation requested. Any verified partial files will be cleaned up.");
      await client.modelAssets.getMoveStatus(moveJobId).then(setMoveStatus);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't cancel model move");
    } finally {
      setMoveAction(null);
    }
  }

  async function resumeMove() {
    if (!moveJobId) return;
    setMoveAction("resume");
    setError(null);
    try {
      await client.modelAssets.resumeMove(moveJobId);
      setMessage("Model move resumed. Jinx will verify each file before switching folders.");
      await client.modelAssets.getMoveStatus(moveJobId).then(setMoveStatus);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't resume model move");
    } finally {
      setMoveAction(null);
    }
  }

  async function rollbackMove() {
    setMoveAction("rollback");
    setError(null);
    try {
      await client.modelAssets.rollbackMove();
      setMoveJobId(null);
      setMoveStatus(null);
      setMessage("Model move rolled back. The original folder remains the active location.");
      await reload();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't roll back model move");
    } finally {
      setMoveAction(null);
    }
  }

  const moveIsActive = moveStatus !== null && ["queued", "running"].includes(moveStatus.status);
  const moveCanResume = moveStatus !== null && ["paused", "interrupted", "error", "cancelled"].includes(moveStatus.status);
  const moveCanRollback = moveStatus !== null && ["done", "paused", "interrupted", "error", "cancelled"].includes(moveStatus.status);
  const moveProgress = moveStatus?.progress == null
    ? moveStatus && moveStatus.bytes_total && moveStatus.bytes_total > 0
      ? moveStatus.bytes_done / moveStatus.bytes_total
      : 0
    : Math.max(0, Math.min(1, moveStatus.progress));

  return (
    <section aria-labelledby="model-asset-management-heading" className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-[0.15em] text-muted-foreground">User-owned files</p>
          <h3 id="model-asset-management-heading" className="mt-1 text-lg font-semibold">Imported model assets</h3>
          <p className="mt-1 max-w-3xl text-sm leading-relaxed text-muted-foreground">
            Select one folder to scan. Jinx records hashes and provenance, reuses compatible files in place, and never removes a connected folder without an explicit review.
          </p>
        </div>
        <Badge variant="secondary" className="gap-1.5 font-mono text-xs"><FolderOpen className="size-3.5" aria-hidden="true" /> {assets.length} tracked</Badge>
      </div>

      <div className="grid gap-3 rounded-xl border p-4 sm:grid-cols-[minmax(0,1fr)_8rem_auto] sm:items-end">
        <div className="space-y-2">
          <Label htmlFor="model-asset-folder">Folder to scan</Label>
          <div className="flex gap-2">
            <Input id="model-asset-folder" value={folder} onChange={(event) => setFolder(event.target.value)} placeholder={nativePickerAvailable ? "Choose a folder…" : "C:\\Users\\you\\ComfyUI\\models"} spellCheck={false} readOnly={nativePickerAvailable} disabled={pending} />
            {nativePickerAvailable && <Button type="button" variant="outline" onClick={() => void chooseFolder()} disabled={pending} aria-label="Choose model folder"><FolderOpen aria-hidden="true" /><span className="sr-only">Choose folder</span></Button>}
          </div>
        </div>
        <div className="space-y-2">
          <Label htmlFor="model-asset-kind">Asset type</Label>
          <Select value={kind} onValueChange={(value) => setKind(value as JinxModelAssetKind)} disabled={pending}>
            <SelectTrigger id="model-asset-kind"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="image">Image</SelectItem>
              <SelectItem value="video">Video</SelectItem>
              <SelectItem value="lora">LoRA</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <Button type="button" onClick={() => void importFolder()} disabled={pending || !folder.trim()}><FolderOpen aria-hidden="true" /> Scan folder</Button>
      </div>

      {loading && <p role="status" className="text-sm text-muted-foreground">Checking tracked model files…</p>}
      {error && <p role="alert" className="rounded-lg border border-destructive/40 bg-destructive/5 px-3 py-2.5 text-sm text-destructive">{error}</p>}
      {message && <p role="status" className="rounded-lg border bg-muted/40 px-3 py-2.5 text-sm text-muted-foreground">{message}</p>}

      {!loading && assets.length > 0 && (
        <div className="divide-y rounded-xl border">
          {assets.map((asset) => (
            <div key={asset.id} className={cn("flex flex-col gap-3 px-4 py-4", selectedId === asset.id && "bg-muted/40")}>
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold">{asset.label}</span>
                    <Badge variant="outline" className="font-mono text-[10px]">{kindLabel(asset.kind)}</Badge>
                    <Badge variant={asset.verified ? "secondary" : "outline"} className="font-mono text-[10px]">{asset.verified ? "verified" : asset.missing_files.length ? "missing files" : "imported"}</Badge>
                  </div>
                  <p className="mt-1 break-all font-mono text-[11px] text-muted-foreground">{asset.key} · {formatSize(asset.size_bytes)} · {asset.ownership}</p>
                  <p className="mt-1 break-all text-xs text-muted-foreground">{asset.root_path}</p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button type="button" variant="outline" size="sm" onClick={() => void inspect(asset)} disabled={pending}>Review removal</Button>
                  <Button type="button" variant="ghost" size="icon" aria-label={`Review removal of ${asset.label}`} onClick={() => void inspect(asset)} disabled={pending}><Trash2 className="size-4" aria-hidden="true" /></Button>
                </div>
              </div>
              {selectedId === asset.id && (
                <div className="grid gap-3 border-t pt-3 lg:grid-cols-[minmax(0,1fr)_minmax(16rem,0.8fr)]">
                  <div className="space-y-2">
                    <p className="text-xs font-semibold uppercase tracking-[0.12em] text-muted-foreground">Move verified files</p>
                    <div className="flex flex-col gap-2 sm:flex-row">
                      <Input value={targetRoot} onChange={(event) => setTargetRoot(event.target.value)} placeholder="C:\\Jinx\\models" aria-label={`Target folder for ${asset.label}`} disabled={pending || Boolean(moveJobId)} />
                      <Button type="button" variant="outline" onClick={() => void move()} disabled={pending || Boolean(moveJobId) || !targetRoot.trim()}>{moveJobId ? "Moving…" : "Move"}</Button>
                    </div>
                    <p className="text-xs text-muted-foreground">The journal supports restart recovery and rollback. Original files stay untouched.</p>
                    {moveStatus && moveJobId && (
                      <div className="space-y-2 rounded-lg border bg-muted/30 p-3" role="status" aria-live="polite">
                        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                          <span className="font-medium">Move {moveStatus.status}</span>
                          <span className="font-mono text-muted-foreground">
                            {Math.round(moveProgress * 100)}% · {moveStatus.move.files_done}/{moveStatus.move.files_total || "?"} files
                          </span>
                        </div>
                        <div
                          className="h-1.5 overflow-hidden rounded-full bg-muted"
                          role="progressbar"
                          aria-label={`Moving ${asset.label}`}
                          aria-valuemin={0}
                          aria-valuemax={100}
                          aria-valuenow={Math.round(moveProgress * 100)}
                        >
                          <span className="block h-full rounded-full bg-primary transition-[width]" style={{ width: `${moveProgress * 100}%` }} />
                        </div>
                        <p className="text-xs text-muted-foreground">
                          {moveStatus.status_text ?? (moveIsActive ? "Verifying model files…" : moveStatus.status === "done" ? "Original files retained for rollback." : "This move can be resumed or rolled back.")}
                        </p>
                        <div className="flex flex-wrap gap-2">
                          {moveCanResume && <Button type="button" variant="outline" size="sm" onClick={() => void resumeMove()} disabled={moveAction !== null}><RefreshCw className="size-3.5" aria-hidden="true" /> {moveAction === "resume" ? "Resuming…" : "Resume"}</Button>}
                          {moveIsActive && <Button type="button" variant="ghost" size="sm" onClick={() => void cancelMove()} disabled={moveAction !== null}><X className="size-3.5" aria-hidden="true" /> Cancel</Button>}
                          {moveCanRollback && <Button type="button" variant="ghost" size="sm" onClick={() => void rollbackMove()} disabled={moveAction !== null}><RotateCcw className="size-3.5" aria-hidden="true" /> {moveAction === "rollback" ? "Rolling back…" : "Rollback"}</Button>}
                        </div>
                      </div>
                    )}
                  </div>
                  {preview && preview.asset.id === asset.id && (
                    <div className="space-y-3 rounded-lg border bg-background p-3">
                      <div>
                        <p className="text-sm font-semibold">Removal review</p>
                        <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{preview.file_removal_note}</p>
                      </div>
                      {preview.references.length > 0 ? (
                        <div role="alert" className="space-y-1 text-xs text-destructive">
                          <p className="font-medium">Removal is blocked by:</p>
                          {preview.references.map((reference) => <p key={`${reference.type}:${reference.label}`}>• {reference.label}</p>)}
                        </div>
                      ) : (
                        <>
                          {preview.can_delete_files && <label className="flex items-start gap-2 text-xs"><input type="checkbox" checked={deleteFiles} onChange={(event) => setDeleteFiles(event.target.checked)} className="mt-0.5" /> Delete the verified files owned by Jinx</label>}
                          <Button type="button" variant="destructive" size="sm" onClick={() => void remove()} disabled={pending}><Trash2 className="size-3.5" aria-hidden="true" /> Confirm removal</Button>
                        </>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
      {!loading && assets.length === 0 && <p className="rounded-xl border px-4 py-5 text-sm text-muted-foreground">No imported or connected model assets yet. Scan a folder to build the inventory.</p>}
    </section>
  );
}
