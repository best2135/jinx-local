"use client";

import {
  Check,
  CircleAlert,
  CircleX,
  Download,
  ExternalLink,
  HardDrive,
  Image as ImageIcon,
  KeyRound,
  Loader2,
  MessageSquare,
  RefreshCw,
  Search,
  ShieldCheck,
  Video,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useJinxClient } from "@/components/JinxClientProvider";
import { useGeneration } from "@/components/GenerationProvider";
import { InstalledModelPicker } from "@/components/InstalledModelPicker";
import { ModelAssetManagement } from "@/components/settings/ModelAssetManagement";
import { LoraLibrarySettings } from "@/app/settings/LoraLibrarySettings";
import { ProgressBar } from "@/components/ProgressBar";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import type { ModelInfo, ModelKind } from "@/lib/api";
import type { JinxCredentialMetadata, JinxImageLoraInfo, JinxSettings, JinxSettingsUpdate, ModelCatalogEntry, ModelCatalogEntryAction, ModelCatalogSnapshot } from "@/lib/jinx-client/types";
import { cn } from "@/lib/utils";

const CHAT_MODEL_SUGGESTIONS = [
  "qwen3.5:9b",
  "llama3.1:8b",
  "mistral-nemo",
  "gemma2:9b",
  "hf.co/mradermacher/gemma-3-1b-it-heretic-abliterated-uncensored-GGUF:Q4_K_M",
];

const CHAT_MODEL_FRIENDLY_NAMES: Record<string, string> = {
  "hf.co/mradermacher/Qwen3.5-9B-Claude-4.6-Opus-Deckard-V4.2-Uncensored-Heretic-Thinking-i1-GGUF:i1-Q4_K_M":
    "Claude Opus Uncensored",
};

type LibraryFilter = "all" | "chat" | "image" | "video";
type InstallationFilter = "all" | "installed" | "available";

interface ModelLibraryProps {
  chatModel: string;
  savedChatModel: string;
  onChatModelChange: (value: string) => void;
  initialChatModelInstalled: boolean;
  installedChatModels: ModelInfo[];
  imageModel: string;
  onImageModelChange: (value: string) => void;
  imageModels: ModelInfo[];
  imageModelsAvailable: boolean;
  videoModel: string;
  onVideoModelChange: (value: string) => void;
  videoModels: ModelInfo[];
  videoModelsAvailable: boolean;
  hfToken: string;
  onHfTokenChange: (value: string) => void;
  settingsAvailable: boolean;
  downloadKind: ModelKind | null;
  downloadKey: string | null;
  /** Host-owned navigation for the desktop static build. */
  onNavigate?: (path: string) => void;
  /** Desktop installs are gated by the signed catalog; legacy registry pulls stay self-hosted-only. */
  isDesktop?: boolean;
}

interface LibraryItem {
  id: string;
  kind: LibraryFilter;
  model: ModelInfo;
}

function shortChatModelLabel(tag: string): string {
  const friendly = CHAT_MODEL_FRIENDLY_NAMES[tag];
  if (friendly) return friendly;
  const hfMatch = /^hf\.co\/[^/]+\/(.+)$/i.exec(tag);
  if (!hfMatch) return tag;
  return hfMatch[1].replace(/-GGUF.*$/i, "").replace(/-i\d+$/i, "");
}

function chatModelInfo(model: ModelInfo): ModelInfo {
  return {
    ...model,
    label: shortChatModelLabel(model.key),
    hint: model.hint ?? "Installed locally through Ollama",
    license: null,
    license_note: null,
    source_url: null,
    downloadable: false,
    capabilities: model.capabilities ?? [],
  };
}

function licenseLabel(license: ModelInfo["license"]) {
  if (license === "gated-hf") return "Hugging Face terms";
  if (license === "gated-civitai") return "Import from CivitAI";
  if (license === "open") return "Open license";
  return "License not supplied";
}

function acquisitionFor(model: ModelInfo) {
  if (model.installed) {
    return {
      label: "Installed",
      description: "Ready to use on this computer.",
      variant: "secondary" as const,
      icon: "check" as const,
    };
  }
  if (!model.source_url || !model.license) {
    return {
      label: "Unavailable",
      description: "Source or license information is incomplete, so installation is disabled.",
      variant: "outline" as const,
      icon: "alert" as const,
    };
  }
  if (model.license === "gated-civitai" || !model.downloadable) {
    return {
      label: "Import only",
      description: "Obtain the file from the listed source and place it in the configured model folder.",
      variant: "outline" as const,
      icon: "external" as const,
    };
  }
  if (model.license === "gated-hf") {
    return {
      label: "Terms required",
      description: "Accept the upstream terms and provide a Hugging Face token before downloading.",
      variant: "outline" as const,
      icon: "shield" as const,
    };
  }
  return {
    label: "Downloadable",
    description: "Jinx can download this entry from its declared source.",
    variant: "secondary" as const,
    icon: "download" as const,
  };
}

function kindLabel(kind: LibraryFilter) {
  return kind === "chat" ? "Chat" : kind === "image" ? "Image" : "Video";
}

function renderKindIcon(kind: LibraryFilter, className: string) {
  if (kind === "chat") return <MessageSquare className={className} aria-hidden="true" />;
  if (kind === "image") return <ImageIcon className={className} aria-hidden="true" />;
  return <Video className={className} aria-hidden="true" />;
}

function renderAcquisitionIcon(name: "check" | "alert" | "external" | "shield" | "download", className: string) {
  if (name === "check") return <Check className={className} aria-hidden="true" />;
  if (name === "alert") return <CircleAlert className={className} aria-hidden="true" />;
  if (name === "external") return <ExternalLink className={className} aria-hidden="true" />;
  if (name === "shield") return <ShieldCheck className={className} aria-hidden="true" />;
  return <Download className={className} aria-hidden="true" />;
}

function formatSize(size: number | null) {
  return size == null ? "Size not reported" : `~${size} GB`;
}

function formatBytes(size: number | null) {
  if (size == null) return "Size not reported";
  if (size < 1024 * 1024 * 1024) return `${(size / (1024 * 1024)).toFixed(0)} MB`;
  return `${(size / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}

const HUGGING_FACE_CREDENTIAL = { kind: "huggingFace" as const, id: "default" };

function isHuggingFaceCredential(metadata: JinxCredentialMetadata) {
  return metadata.reference.kind === HUGGING_FACE_CREDENTIAL.kind && metadata.reference.id === HUGGING_FACE_CREDENTIAL.id;
}

function SecureHuggingFaceAccess({
  saved,
  onSavedChange,
}: {
  saved: boolean;
  onSavedChange: (saved: boolean) => void;
}) {
  const client = useJinxClient();
  const [secret, setSecret] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void client.settings.credentials
      .listMetadata()
      .then((metadata) => {
        if (!cancelled) onSavedChange(metadata.some(isHuggingFaceCredential));
      })
      .catch((cause) => {
        if (!cancelled) setError(cause instanceof Error ? cause.message : "couldn't read saved credentials");
      });
    return () => {
      cancelled = true;
    };
  }, [client, onSavedChange]);

  async function saveCredential() {
    if (!secret.trim()) {
      setError("Enter a Hugging Face token first.");
      return;
    }
    setPending(true);
    setError(null);
    setMessage(null);
    try {
      await client.settings.credentials.store({ ...HUGGING_FACE_CREDENTIAL, secret });
      setSecret("");
      onSavedChange(true);
      setMessage(saved ? "Token replaced in Windows Credential Manager." : "Token saved in Windows Credential Manager.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't save the token");
    } finally {
      setPending(false);
    }
  }

  async function removeCredential() {
    setPending(true);
    setError(null);
    setMessage(null);
    try {
      await client.settings.credentials.delete(HUGGING_FACE_CREDENTIAL);
      setSecret("");
      onSavedChange(false);
      setMessage("Token removed from Windows Credential Manager.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't remove the token");
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="flex flex-col gap-4 rounded-xl border px-5 py-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-3">
          <KeyRound className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <div>
            <Label htmlFor="hf-token-secure" className="text-sm font-semibold">Hugging Face access token</Label>
            <p id="hf-token-secure-help" className="mt-1 max-w-xl text-sm leading-relaxed text-muted-foreground">
              Used only for gated model downloads. The token stays in Windows Credential Manager and is never shown after saving.
            </p>
          </div>
        </div>
        <Badge variant={saved ? "secondary" : "outline"} className="font-mono text-xs">{saved ? "saved" : "not saved"}</Badge>
      </div>
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start">
        <Input
          id="hf-token-secure"
          type="password"
          value={secret}
          onChange={(event) => {
            setSecret(event.target.value);
            setError(null);
            setMessage(null);
          }}
          aria-describedby="hf-token-secure-help"
          autoComplete="new-password"
          spellCheck={false}
          placeholder={saved ? "Enter a new token to replace it" : "hf_…"}
          className="text-sm sm:max-w-sm"
          disabled={pending}
        />
        <div className="flex flex-wrap gap-2">
          <Button type="button" onClick={() => void saveCredential()} disabled={pending || !secret.trim()}>
            {pending ? "Saving…" : saved ? "Replace token" : "Save token"}
          </Button>
          {saved && (
            <Button type="button" variant="outline" onClick={() => void removeCredential()} disabled={pending}>
              Remove token
            </Button>
          )}
        </div>
      </div>
      {message && <p role="status" className="text-sm text-muted-foreground">{message}</p>}
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      <a href="https://huggingface.co/settings/tokens" target="_blank" rel="noreferrer" className="inline-flex min-h-11 w-fit items-center text-sm font-medium text-primary underline-offset-4 hover:underline">
        Manage Hugging Face tokens <ExternalLink className="ml-1 size-3.5" aria-hidden="true" />
      </a>
    </div>
  );
}

function catalogKindLabel(kind: ModelCatalogEntry["kind"]) {
  return kind === "chat" ? "Chat" : kind === "image" ? "Image" : kind === "video" ? "Video" : "LoRA";
}

function catalogActionLabel(action: ModelCatalogEntryAction) {
  if (action === "download") return "Download";
  if (action === "review-terms") return "Review terms";
  if (action === "import-manually") return "Import manually";
  return "Unavailable";
}

function catalogActionVariant(action: ModelCatalogEntryAction) {
  return action === "download" ? ("secondary" as const) : action === "unavailable" ? ("destructive" as const) : ("outline" as const);
}

function CatalogEntryCard({
  entry,
  activeDownload,
  accepting,
  credentialReady,
  onAccept,
  onDownload,
  onPause,
  onResume,
  onCancel,
}: {
  entry: ModelCatalogEntry;
  activeDownload: CatalogDownloadState | null;
  accepting: boolean;
  credentialReady: boolean;
  onAccept: () => void;
  onDownload: () => void;
  onPause: () => void;
  onResume: () => void;
  onCancel: () => void;
}) {
  const isActive = activeDownload?.key === entry.key;
  const isRunning = isActive && (activeDownload.status === "queued" || activeDownload.status === "running");
  const isPaused = isActive && activeDownload.status === "paused";
  const hasFinished = isActive && activeDownload.status === "done";
  const hasFailed = isActive && ["error", "cancelled", "interrupted"].includes(activeDownload.status);
  const sourceUrl = entry.source?.url ?? entry.license?.url ?? entry.rights?.terms_url ?? null;
  const sourceLabel = entry.source ? `${entry.source.provider}${entry.source.revision ? ` · ${entry.source.revision}` : ""}` : "Not supplied";
  const hardware = entry.hardware.min_vram_gb == null ? "Hardware not specified" : `${entry.hardware.min_vram_gb} GB VRAM minimum`;
  const licenseLabel = entry.license?.identifier ?? "License not supplied";
  const credentialRequired = entry.acquisition.mode === "gated-user-authorized" && entry.source?.provider === "huggingface";
  const canDownload = !credentialRequired || credentialReady;

  return (
    <article className="flex flex-col gap-4 rounded-xl border p-4 sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h4 className="break-words text-base font-semibold">{entry.label}</h4>
            <Badge variant="outline" className="font-mono text-[10px]">{catalogKindLabel(entry.kind)}</Badge>
          </div>
          <p className="mt-1 break-all font-mono text-xs text-muted-foreground">{entry.key} · v{entry.version ?? "unknown"}</p>
        </div>
        <div className="flex flex-wrap items-center justify-end gap-2">
          {entry.installed && <Badge variant="secondary" className="gap-1 font-mono text-[10px]"><Check className="size-3" aria-hidden="true" /> Installed</Badge>}
          <Badge variant={catalogActionVariant(entry.action)} className="font-mono text-[10px]">{catalogActionLabel(entry.action)}</Badge>
        </div>
      </div>

      <dl className="grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
        <div className="min-w-0"><dt className="text-xs text-muted-foreground">Source</dt><dd className="mt-1 break-words font-medium">{sourceLabel}</dd></div>
        <div className="min-w-0"><dt className="text-xs text-muted-foreground">License / rights</dt><dd className="mt-1 break-words font-medium">{licenseLabel} · {entry.rights?.commercial_use ?? "unknown"}</dd></div>
        <div className="min-w-0"><dt className="text-xs text-muted-foreground">Storage</dt><dd className="mt-1 break-words font-medium">{formatBytes(entry.storage.download_size_bytes)} download · {formatBytes(entry.storage.install_size_bytes)} installed</dd></div>
        <div className="min-w-0"><dt className="text-xs text-muted-foreground">Hardware</dt><dd className="mt-1 break-words font-medium">{hardware}</dd></div>
      </dl>

      {entry.action === "unavailable" && entry.blocked_reasons.length > 0 && (
        <p className="flex items-start gap-2 rounded-lg bg-destructive/5 px-3 py-2.5 text-sm text-muted-foreground">
          <CircleX className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
          <span>Unavailable: {entry.blocked_reasons.join(", ")}</span>
        </p>
      )}
      {entry.action === "review-terms" && (
        <p className="flex items-start gap-2 rounded-lg bg-muted/60 px-3 py-2.5 text-sm text-muted-foreground">
          <ShieldCheck className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span>Review the declared license and source terms before Jinx can download this model.</span>
        </p>
      )}
      {entry.action === "import-manually" && (
        <p className="flex items-start gap-2 rounded-lg bg-muted/60 px-3 py-2.5 text-sm text-muted-foreground">
          <ExternalLink className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span>This source is browser/manual only. Jinx will not mirror or auto-download it.</span>
        </p>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3 border-t pt-3">
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
          <span>{entry.files.length} file{entry.files.length === 1 ? "" : "s"}</span>
          <span>{entry.storage.library_subfolder ?? "model library"}</span>
          {entry.acceptance.accepted_at && <span>Terms accepted {new Date(entry.acceptance.accepted_at).toLocaleDateString()}</span>}
          {sourceUrl && <a href={sourceUrl} target="_blank" rel="noreferrer" className="inline-flex min-h-8 items-center gap-1 font-medium text-primary underline-offset-4 hover:underline">View terms/source <ExternalLink className="size-3" aria-hidden="true" /></a>}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {entry.action === "review-terms" && (
            <Button type="button" variant="outline" onClick={onAccept} disabled={accepting}>
              {accepting ? <Loader2 className="animate-spin" aria-hidden="true" /> : <ShieldCheck aria-hidden="true" />}
              {accepting ? "Saving…" : "I accept these terms"}
            </Button>
          )}
          {entry.action === "download" && !entry.installed && !isRunning && !isPaused && !hasFailed && (
            <Button type="button" onClick={onDownload} disabled={!canDownload || Boolean(activeDownload && activeDownload.status !== "done" && activeDownload.status !== "error" && activeDownload.status !== "cancelled" && activeDownload.status !== "interrupted")}>
              <Download aria-hidden="true" /> Download
            </Button>
          )}
          {isRunning && (
            <Button type="button" variant="outline" onClick={onPause}>
              Pause
            </Button>
          )}
          {isPaused && <Button type="button" variant="outline" onClick={onResume}><RefreshCw aria-hidden="true" /> Resume</Button>}
          {(isRunning || isPaused) && <Button type="button" variant="ghost" onClick={onCancel}>Cancel</Button>}
          {hasFinished && <span role="status" className="text-sm text-muted-foreground">Download complete.</span>}
          {hasFailed && <Button type="button" variant="outline" onClick={onDownload} disabled={!canDownload}>Retry / resume</Button>}
        </div>
      </div>
      {credentialRequired && !credentialReady && <p className="text-sm text-muted-foreground">Add a Hugging Face token in Download access before downloading this gated source.</p>}
      {(isRunning || isPaused) && (
        <div className="flex flex-col gap-1.5" role="status" aria-live="polite">
          <ProgressBar progress={activeDownload.progress} label={`Downloading ${entry.label}`} />
          <span className="font-mono text-xs text-muted-foreground">{activeDownload.statusText ?? (activeDownload.status === "queued" ? "Queued…" : activeDownload.status === "paused" ? "Paused" : `${Math.round((activeDownload.progress ?? 0) * 100)}% downloaded`)}</span>
        </div>
      )}
      {isActive && activeDownload.status === "error" && activeDownload.error && <p role="alert" className="break-words text-sm text-destructive">{activeDownload.error}</p>}
    </article>
  );
}

type CatalogDownloadState = {
  key: string;
  jobId: string;
  status: "queued" | "running" | "paused" | "done" | "error" | "cancelled" | "interrupted";
  progress: number | null;
  statusText: string | null;
  error: string | null;
};

function ModelCatalogSection({ hfTokenSaved }: { hfTokenSaved: boolean }) {
  const client = useJinxClient();
  const [snapshot, setSnapshot] = useState<ModelCatalogSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [acceptingKey, setAcceptingKey] = useState<string | null>(null);
  const [download, setDownload] = useState<CatalogDownloadState | null>(null);
  const pollInFlight = useRef(false);

  const loadCatalog = useCallback(async (refresh = false) => {
    if (refresh) setRefreshing(true);
    else setLoading(true);
    setError(null);
    try {
      const next = refresh ? await client.modelCatalog.refresh() : await client.modelCatalog.get();
      setSnapshot(next);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't read the signed model catalog");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [client]);

  useEffect(() => {
    void loadCatalog();
  }, [loadCatalog]);

  useEffect(() => {
    if (!download || ["done", "error", "cancelled", "interrupted"].includes(download.status)) return;
    const jobId = download.jobId;
    let stopped = false;
    async function poll() {
      if (stopped || pollInFlight.current || !jobId) return;
      pollInFlight.current = true;
      try {
        const status = await client.modelCatalog.getDownloadStatus(jobId);
        if (stopped) return;
        setDownload((current) => current ? { ...current, ...status } : current);
        if (status.status === "done") await loadCatalog(true);
      } catch (cause) {
        if (!stopped) setDownload((current) => current ? { ...current, status: "error", error: cause instanceof Error ? cause.message : "couldn't check download status" } : current);
      } finally {
        pollInFlight.current = false;
      }
    }
    const id = window.setInterval(() => void poll(), 2000);
    void poll();
    return () => {
      stopped = true;
      window.clearInterval(id);
    };
  }, [client, download, loadCatalog]);

  async function accept(entry: ModelCatalogEntry) {
    setAcceptingKey(entry.key);
    setError(null);
    try {
      await client.modelCatalog.accept(entry.key);
      await loadCatalog(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't record model terms acceptance");
    } finally {
      setAcceptingKey(null);
    }
  }

  async function startDownload(entry: ModelCatalogEntry) {
    setError(null);
    try {
      const existing = download?.key === entry.key && download.jobId ? download : null;
      if (existing && ["error", "cancelled", "interrupted"].includes(existing.status)) {
        await client.downloads.retry(existing.jobId);
        setDownload((current) => current ? { ...current, status: "queued", statusText: "Queued", error: null } : current);
        return;
      }
      const started = await client.modelCatalog.startDownload(entry.key);
      setDownload({ key: entry.key, jobId: started.job_id, status: "queued", progress: null, statusText: null, error: null });
    } catch (cause) {
      setDownload({ key: entry.key, jobId: "", status: "error", progress: null, statusText: null, error: cause instanceof Error ? cause.message : "couldn't start the catalog download" });
    }
  }

  async function pauseDownload() {
    if (!download?.jobId) return;
    try {
      await client.downloads.pause(download.jobId);
      setDownload((current) => current ? { ...current, status: "paused", statusText: "Paused" } : current);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't pause the catalog download");
    }
  }

  async function resumeDownload() {
    if (!download?.jobId) return;
    try {
      await client.downloads.resume(download.jobId);
      setDownload((current) => current ? { ...current, status: "queued", statusText: "Queued", error: null } : current);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't resume the catalog download");
    }
  }

  async function cancelDownload() {
    if (!download?.jobId) return;
    try {
      await client.downloads.cancel(download.jobId);
      setDownload((current) => current ? { ...current, status: "cancelled", statusText: "Cancelled" } : current);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't cancel the catalog download");
    }
  }

  const phase = snapshot?.status === "verified" ? "verified" : snapshot?.status === "stale" ? "stale" : snapshot?.status === "invalid" ? "invalid" : "unavailable";
  const entries = snapshot?.entries ?? [];

  return (
    <section aria-labelledby="model-catalog-heading" className="flex flex-col gap-4 rounded-xl border bg-muted/10 p-4 sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <p className="font-mono text-[11px] uppercase tracking-[0.15em] text-muted-foreground">Curated desktop catalog</p>
            <Badge variant={phase === "verified" ? "secondary" : phase === "invalid" || phase === "stale" ? "destructive" : "outline"} className="gap-1 font-mono text-[10px] uppercase">
              {phase === "verified" ? <ShieldCheck className="size-3" aria-hidden="true" /> : <CircleAlert className="size-3" aria-hidden="true" />}
              {phase}
            </Badge>
          </div>
          <h3 id="model-catalog-heading" className="mt-2 text-lg font-semibold">Verified Model Catalog</h3>
          <p className="mt-1 max-w-3xl text-sm leading-relaxed text-muted-foreground">
            Curated entries are enabled only after the local signed catalog passes verification. Source, license, size, and hardware details stay attached to every action.
          </p>
        </div>
        <Button type="button" variant="outline" onClick={() => void loadCatalog(true)} disabled={loading || refreshing}>
          <RefreshCw className={refreshing ? "size-4 animate-spin" : "size-4"} aria-hidden="true" />
          {refreshing ? "Refreshing…" : "Refresh catalog"}
        </Button>
      </div>

      {loading && <div role="status" aria-busy="true" className="flex items-center gap-2 rounded-lg border bg-background px-3 py-3 text-sm text-muted-foreground"><Loader2 className="size-4 animate-spin" aria-hidden="true" /> Checking the signed catalog…</div>}
      {error && <div role="alert" className="flex items-start gap-2 rounded-lg border border-destructive/40 bg-destructive/5 px-3 py-3 text-sm text-muted-foreground"><CircleX className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" /><span>{error}{snapshot ? " The last catalog result remains below for review." : ""}</span></div>}
      {!loading && !error && snapshot && phase !== "verified" && <p className="rounded-lg border bg-background px-3 py-3 text-sm text-muted-foreground">No catalog actions are enabled until a trusted local cache verifies. {snapshot.error ?? "Configure the signed catalog cache for this desktop."}</p>}

      {phase === "verified" && (
        <>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground"><span>Catalog {snapshot?.catalog_version}</span><span>{entries.length} entries</span>{snapshot?.verified_at && <span>Verified {new Date(snapshot.verified_at).toLocaleString()}</span>}</div>
          <div className="grid gap-3">{entries.map((entry) => <CatalogEntryCard key={entry.key} entry={entry} activeDownload={download} accepting={acceptingKey === entry.key} credentialReady={hfTokenSaved} onAccept={() => void accept(entry)} onDownload={() => void startDownload(entry)} onPause={() => void pauseDownload()} onResume={() => void resumeDownload()} onCancel={() => void cancelDownload()} />)}</div>
          {entries.length === 0 && <p className="rounded-lg border bg-background px-3 py-3 text-sm text-muted-foreground">The verified catalog has no entries for this client.</p>}
        </>
      )}
    </section>
  );
}

function SettingsModelSelector({
  kind,
  models,
  selectedKey,
  onSelectionChange,
  available,
  disabled,
  onNavigate,
  isDesktop,
}: {
  kind: "image" | "video";
  models: ModelInfo[];
  selectedKey: string;
  onSelectionChange: (key: string) => void;
  available: boolean;
  disabled: boolean;
  onNavigate?: (path: string) => void;
  isDesktop?: boolean;
}) {
  if (isDesktop && models.length === 0) {
    return (
      <div className="min-w-0 rounded-lg border border-dashed px-4 py-3">
        <div className="flex items-center justify-between gap-3">
          <p className="text-sm font-medium">Default {kind} model</p>
          <Badge variant="outline" className="font-mono text-[10px]">{available ? "Not installed" : "Unavailable"}</Badge>
        </div>
        <p className="mt-1 text-sm leading-relaxed text-muted-foreground">
          {available
            ? `No signed ${kind} models are installed yet. Open Model Library to install one.`
            : kind === "video"
              ? "Video is not enabled for this desktop release or the current computer."
              : `The local ${kind} model service is unavailable.`}
        </p>
        {onNavigate && available && (
          <Button type="button" variant="link" size="sm" className="mt-2 h-auto px-0" onClick={() => onNavigate("/models")}>
            Open Model Library
          </Button>
        )}
      </div>
    );
  }
  if (!available && models.length === 0) {
    return (
      <div className="min-w-0 rounded-lg border border-dashed px-4 py-3">
        <div className="flex items-center justify-between gap-3">
          <p className="text-sm font-medium">Default {kind} model</p>
          <Badge variant="outline" className="font-mono text-[10px]">Unavailable</Badge>
        </div>
        <p className="mt-1 text-sm leading-relaxed text-muted-foreground">
          {kind === "video" ? "Video is not enabled for this desktop release or the current computer." : `The local ${kind} model service is unavailable.`}
        </p>
      </div>
    );
  }
  return (
    <div className="min-w-0">
      <div className="mb-2 flex items-center justify-between gap-3">
        <div>
          <p className="text-sm font-medium">Default {kind} model</p>
          <p className="mt-1 text-sm text-muted-foreground">Used when you open the {kind} workspace.</p>
        </div>
        <Badge variant="secondary" className="font-mono text-xs">
          {models.filter((model) => model.installed).length} installed
        </Badge>
      </div>
      <InstalledModelPicker
        kind={kind}
        models={models}
        selectedKey={selectedKey}
        onSelectionChange={onSelectionChange}
        helperText={`Choose an installed ${kind} model. Download others below.`}
        loadError={available ? null : `The local ${kind} model registry is unavailable.`}
        emptyMessage={`No ${kind} models are installed yet. Download one below.`}
        disabled={disabled}
        menuPlacement="below"
        onManage={onNavigate ? () => onNavigate(isDesktop ? "/models" : "/settings?section=models") : undefined}
      />
    </div>
  );
}

function DownloadAction({
  model,
  kind,
  hfTokenSaved,
}: {
  model: ModelInfo;
  kind: "image" | "video";
  hfTokenSaved: boolean;
}) {
  const { models } = useGeneration();
  const isActiveJob = models.kind === kind && models.key === model.key;
  const downloading = isActiveJob && (models.status === "queued" || models.status === "running");
  const anotherDownloadRunning = !isActiveJob && (models.status === "queued" || models.status === "running");
  const installed = model.installed || (isActiveJob && models.status === "done");
  const canAutoDownload = model.downloadable && (model.license !== "gated-hf" || hfTokenSaved);

  if (installed) {
    return (
      <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status" aria-live="polite">
        <Check className="size-4 text-foreground" />
        Installed and ready
      </div>
    );
  }

  if (!model.downloadable) {
    return null;
  }

  if (downloading) {
    return (
      <div className="flex flex-col gap-2">
        <ProgressBar progress={models.progress} label={`Downloading ${model.label}`} />
        <span role="status" aria-live="polite" className="font-mono text-xs text-muted-foreground">
          {models.status === "queued"
            ? "Queued — one download at a time"
            : models.progress != null
              ? `${Math.round(models.progress * 100)}% downloaded`
              : "Downloading…"}
        </span>
      </div>
    );
  }

  return (
    <div className="flex flex-col items-start gap-2">
      <Button
        type="button"
        disabled={!canAutoDownload || anotherDownloadRunning}
        onClick={() => void models.start(kind, model.key)}
      >
        <Download />
        Download model
      </Button>
      {!canAutoDownload && model.license === "gated-hf" && (
        <p className="text-[13px] text-muted-foreground">Add a Hugging Face token in Download access below.</p>
      )}
      {anotherDownloadRunning && (
        <p className="text-[13px] text-muted-foreground">Another model download is already in progress.</p>
      )}
      {isActiveJob && models.status === "error" && (
        <p role="alert" className="text-[13px] text-destructive">
          {models.error}
        </p>
      )}
    </div>
  );
}

function ChatModelInstall({
  chatModel,
  onChatModelChange,
  disabled,
}: {
  chatModel: string;
  onChatModelChange: (value: string) => void;
  disabled: boolean;
}) {
  const { models } = useGeneration();
  const [tag, setTag] = useState(chatModel);
  const [open, setOpen] = useState(false);
  const isActiveJob = models.kind === "chat" && models.key === tag;
  const pulling = isActiveJob && (models.status === "queued" || models.status === "running");
  const anotherDownloadRunning = !isActiveJob && (models.status === "queued" || models.status === "running");
  const justPulled = isActiveJob && models.status === "done";

  return (
    <Accordion
      type="single"
      collapsible
      value={open ? "install" : ""}
      onValueChange={(value) => setOpen(value === "install")}
      className="border-t"
    >
      <AccordionItem value="install" className="border-b-0">
        <AccordionTrigger className="min-h-11 py-3 text-sm hover:no-underline">
          Install another chat model
        </AccordionTrigger>
        <AccordionContent>
          <div className="flex flex-col gap-3 pb-1 pt-1">
            <div>
              <Label htmlFor="chat-model-tag" className="text-sm font-semibold">
                Ollama model tag
              </Label>
              <p id="chat-model-tag-help" className="mt-1 text-sm text-muted-foreground">
                Pull a model by its Ollama tag. The model stays on this computer.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Input
                id="chat-model-tag"
                name="chat_model_tag"
                type="text"
                value={tag}
                onChange={(event) => setTag(event.target.value)}
                placeholder="e.g. llama3.1:8b"
                autoComplete="off"
                spellCheck={false}
                disabled={disabled}
                aria-describedby="chat-model-tag-help"
                className="min-w-0 flex-1 text-[15px]"
              />
              <Button
                type="button"
                disabled={disabled || pulling || anotherDownloadRunning || !tag.trim()}
                onClick={() => void models.start("chat", tag.trim())}
              >
                {pulling ? "Pulling…" : "Pull model"}
              </Button>
            </div>
            <div className="flex flex-wrap gap-2">
              {CHAT_MODEL_SUGGESTIONS.map((suggestion) => (
                <Button
                  key={suggestion}
                  type="button"
                  variant="outline"
                  size="sm"
                  title={suggestion}
                  disabled={disabled}
                  onClick={() => setTag(suggestion)}
                  className="block max-w-[240px] truncate text-left font-normal"
                >
                  {shortChatModelLabel(suggestion)}
                </Button>
              ))}
            </div>
            {anotherDownloadRunning && (
              <p className="text-sm text-muted-foreground">Another model download is already in progress.</p>
            )}
            {pulling && (
              <div className="flex flex-col gap-1.5">
                <ProgressBar progress={models.progress} label={`Pulling ${tag}`} />
                <span role="status" aria-live="polite" className="break-words font-mono text-xs text-muted-foreground">
                  {models.statusText ?? (models.status === "queued" ? "Queued…" : "Pulling…")}
                </span>
              </div>
            )}
            {isActiveJob && models.status === "error" && (
              <p role="alert" className="text-sm text-destructive">
                {models.error}
              </p>
            )}
            {justPulled && (
              <div role="status" aria-live="polite" className="flex flex-wrap items-center gap-2">
                <p className="text-sm text-muted-foreground">Download complete.</p>
                {chatModel !== tag && (
                  <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={() => onChatModelChange(tag)}>
                    Use as default
                  </Button>
                )}
              </div>
            )}
          </div>
        </AccordionContent>
      </AccordionItem>
    </Accordion>
  );
}

function ModelDetails({
  item,
  hfTokenSaved,
  onChatModelChange,
  chatModel,
}: {
  item: LibraryItem;
  hfTokenSaved: boolean;
  onChatModelChange: (value: string) => void;
  chatModel: string;
}) {
  const { model, kind } = item;
  const acquisition = acquisitionFor(model);
  const isChat = kind === "chat";

  return (
    <div className="flex h-full min-h-[22rem] flex-col">
      <div className="flex items-start justify-between gap-4 border-b px-5 py-5">
        <div className="flex min-w-0 items-start gap-3">
          <span className="mt-0.5 grid size-9 shrink-0 place-items-center rounded-lg bg-muted text-muted-foreground">
            {renderKindIcon(kind, "size-4")}
          </span>
          <div className="min-w-0">
            <h4 className="break-words text-base font-semibold tracking-[-0.015em]">{model.label}</h4>
            <p className="mt-1 text-sm text-muted-foreground">{kindLabel(kind)} model</p>
          </div>
        </div>
        <Badge variant={acquisition.variant} className="shrink-0 gap-1 font-mono text-[11px]">
          {renderAcquisitionIcon(acquisition.icon, "size-3")}
          {acquisition.label}
        </Badge>
      </div>

      <div className="flex flex-1 flex-col gap-5 px-5 py-5">
        {model.hint && <p className="max-w-xl text-sm leading-relaxed text-muted-foreground">{model.hint}</p>}

        <dl className="grid gap-3 text-sm sm:grid-cols-2">
          <div className="min-w-0">
            <dt className="text-xs text-muted-foreground">Purpose</dt>
            <dd className="mt-1 font-medium">{kindLabel(kind)}</dd>
          </div>
          <div className="min-w-0">
            <dt className="text-xs text-muted-foreground">Download size</dt>
            <dd className="mt-1 font-medium">{formatSize(model.size_gb)}</dd>
          </div>
          <div className="min-w-0">
            <dt className="text-xs text-muted-foreground">License</dt>
            <dd className="mt-1 font-medium">{licenseLabel(model.license)}</dd>
          </div>
          <div className="min-w-0">
            <dt className="text-xs text-muted-foreground">Model key</dt>
            <dd className="mt-1 truncate font-mono text-xs" title={model.key}>{model.key}</dd>
          </div>
        </dl>

        <div className="flex flex-col gap-3 border-t pt-4">
          <div className="flex items-start gap-2">
            {renderAcquisitionIcon(acquisition.icon, "mt-0.5 size-4 shrink-0 text-muted-foreground")}
            <p className="text-sm leading-relaxed text-muted-foreground">{acquisition.description}</p>
          </div>
          {model.license_note && (
            <p className="rounded-lg bg-muted/60 px-3 py-2.5 text-[13px] leading-relaxed text-muted-foreground">
              {model.license_note}
            </p>
          )}
          {model.source_url && (
            <a
              href={model.source_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex min-h-11 w-fit items-center gap-1.5 text-sm font-medium text-primary underline-offset-4 hover:underline"
            >
              View upstream source <ExternalLink className="size-3.5" aria-hidden="true" />
            </a>
          )}
        </div>

        {isChat ? (
          <div className="mt-auto flex flex-col gap-2 border-t pt-4">
            {chatModel === model.key ? (
              <p className="flex items-center gap-2 text-sm text-muted-foreground"><Check className="size-4 text-foreground" /> Default for new chats</p>
            ) : (
              <Button type="button" variant="outline" onClick={() => onChatModelChange(model.key)}>
                Use as default chat model
              </Button>
            )}
          </div>
        ) : (
          <div className="mt-auto border-t pt-4">
            <DownloadAction model={model} kind={kind === "image" ? "image" : "video"} hfTokenSaved={hfTokenSaved} />
          </div>
        )}
      </div>
    </div>
  );
}

function ModelListRow({ item, selected, onSelect, registerRef }: {
  item: LibraryItem;
  selected: boolean;
  onSelect: () => void;
  registerRef: (element: HTMLButtonElement | null) => void;
}) {
  const acquisition = acquisitionFor(item.model);
  const statusLabel = item.model.installed ? "Installed" : acquisition.label;

  return (
    <button
      ref={registerRef}
      type="button"
      onClick={onSelect}
      aria-pressed={selected}
      className={cn(
        "flex min-h-[4.25rem] w-full items-center gap-3 border-b px-3 py-3 text-left transition-colors last:border-b-0 hover:bg-muted/50 focus-visible:z-10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
        selected && "bg-muted",
      )}
    >
      <span className="grid size-8 shrink-0 place-items-center rounded-md border bg-background text-muted-foreground">
        {renderKindIcon(item.kind, "size-4")}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-medium" title={item.model.label}>{item.model.label}</span>
        <span className="mt-0.5 block truncate text-xs text-muted-foreground">{kindLabel(item.kind)} · {formatSize(item.model.size_gb)}</span>
      </span>
      <Badge variant={item.model.installed ? "secondary" : "outline"} className="shrink-0 font-mono text-[10px]">
        {statusLabel}
      </Badge>
    </button>
  );
}

export function ModelLibrary({
  chatModel,
  savedChatModel,
  onChatModelChange,
  initialChatModelInstalled,
  installedChatModels,
  imageModel,
  onImageModelChange,
  imageModels,
  imageModelsAvailable,
  videoModel,
  onVideoModelChange,
  videoModels,
  videoModelsAvailable,
  hfToken,
  onHfTokenChange,
  settingsAvailable,
  downloadKind,
  downloadKey,
  onNavigate,
  isDesktop = false,
}: ModelLibraryProps) {
  const { models } = useGeneration();
  const client = useJinxClient();
  const secureCredentialStore = client.settings.capabilities.credentialStore === "windows-credential-manager";
  const [hfCredentialSaved, setHfCredentialSaved] = useState(false);
  const hfTokenSaved = secureCredentialStore ? hfCredentialSaved : Boolean(hfToken.trim());
  const handleHfCredentialSavedChange = useCallback((saved: boolean) => setHfCredentialSaved(saved), []);
  const [filter, setFilter] = useState<LibraryFilter>("all");
  const [installationFilter, setInstallationFilter] = useState<InstallationFilter>("all");
  const [search, setSearch] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const itemRefs = useRef(new Map<string, HTMLButtonElement>());

  const items = useMemo<LibraryItem[]>(
    () => [
      ...installedChatModels.map((model) => ({ id: `chat:${model.key}`, kind: "chat" as const, model: chatModelInfo(model) })),
      ...imageModels.map((model) => ({ id: `image:${model.key}`, kind: "image" as const, model })),
      ...videoModels.map((model) => ({ id: `video:${model.key}`, kind: "video" as const, model })),
    ],
    [installedChatModels, imageModels, videoModels],
  );

  const filteredItems = useMemo(() => {
    const query = search.trim().toLowerCase();
    return items.filter((item) => {
      if (filter !== "all" && item.kind !== filter) return false;
      if (installationFilter === "installed" && !item.model.installed) return false;
      if (installationFilter === "available" && item.model.installed) return false;
      if (!query) return true;
      return `${item.model.label} ${item.model.key} ${item.model.hint ?? ""}`.toLowerCase().includes(query);
    });
  }, [filter, installationFilter, items, search]);

  useEffect(() => {
    if (!downloadKind || !downloadKey) return;
    const id = `${downloadKind}:${downloadKey}`;
    const frame = window.requestAnimationFrame(() => {
      itemRefs.current.get(id)?.scrollIntoView({ behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "nearest" });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [downloadKey, downloadKind, items]);

  const requestedId = downloadKind && downloadKey ? `${downloadKind}:${downloadKey}` : null;
  const preferredId = selectedId ?? requestedId;
  const selectedItem = items.find((item) => item.id === preferredId) ?? filteredItems[0] ?? items[0] ?? null;
  const installedCount = items.filter((item) => item.model.installed).length;
  const availableCount = items.filter((item) => !item.model.installed).length;
  const totalCount = items.length;

  return (
    <div className="flex flex-col gap-8">
      <ModelCatalogSection hfTokenSaved={hfTokenSaved} />
      <ModelAssetManagement />

      {!isDesktop && <section aria-labelledby="model-library-heading" className="flex flex-col gap-5">
        <div className="flex flex-col gap-2">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <p className="font-mono text-[11px] uppercase tracking-[0.15em] text-muted-foreground">Advanced self-hosted registry</p>
              <h3 id="model-library-heading" className="text-xl font-semibold tracking-[-0.025em]">Model Library</h3>
              <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
                Choose from the local registry used by the self-hosted edition. Installations stay on this computer; source and license guidance is shown before every download.
              </p>
            </div>
            <Badge variant="secondary" className="gap-1.5 font-mono text-xs">
              <HardDrive className="size-3.5" aria-hidden="true" /> {installedCount} installed
            </Badge>
          </div>
        </div>

        <div className="grid grid-cols-3 divide-x rounded-xl border" aria-label="Model library summary">
          <div className="min-w-0 px-3 py-3 sm:px-4">
            <p className="text-xs text-muted-foreground">All models</p>
            <p className="mt-1 font-mono text-lg">{totalCount}</p>
          </div>
          <div className="min-w-0 px-3 py-3 sm:px-4">
            <p className="text-xs text-muted-foreground">Installed</p>
            <p className="mt-1 font-mono text-lg">{installedCount}</p>
          </div>
          <div className="min-w-0 px-3 py-3 sm:px-4">
            <p className="text-xs text-muted-foreground">Available to review</p>
            <p className="mt-1 font-mono text-lg">{availableCount}</p>
          </div>
        </div>

        <div className="overflow-hidden rounded-xl border">
          <div className="flex flex-col gap-3 border-b p-3 sm:p-4">
            <div className="flex flex-col gap-3 sm:flex-row">
              <div className="relative min-w-0 flex-1">
                <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
                <Input
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                  placeholder="Search model library…"
                  aria-label="Search model library"
                  className="h-11 pl-9"
                />
              </div>
              <Select value={installationFilter} onValueChange={(value) => setInstallationFilter(value as InstallationFilter)}>
                <SelectTrigger className="h-11 w-full sm:w-44" aria-label="Filter by installation state">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All states</SelectItem>
                  <SelectItem value="installed">Installed</SelectItem>
                  <SelectItem value="available">Not installed</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="flex gap-1 overflow-x-auto" role="group" aria-label="Filter model categories">
              {(["all", "chat", "image", "video"] as const).map((value) => {
                const active = filter === value;
                const count = value === "all" ? items.length : items.filter((item) => item.kind === value).length;
                return (
                  <Button
                    key={value}
                    type="button"
                    variant={active ? "secondary" : "ghost"}
                    size="sm"
                    aria-pressed={active}
                    onClick={() => setFilter(value)}
                    className="shrink-0 gap-1.5 rounded-lg"
                  >
                    {value === "all" ? "All" : kindLabel(value)}
                    <span className="font-mono text-[10px] text-muted-foreground">{count}</span>
                  </Button>
                );
              })}
            </div>
          </div>

          <div className="grid min-h-[22rem] lg:grid-cols-[minmax(19rem,0.9fr)_minmax(0,1.1fr)]">
            <div className="min-w-0 border-b lg:border-b-0 lg:border-r">
              <div className="flex items-center justify-between gap-3 border-b px-3 py-2.5">
                <span className="font-mono text-[11px] uppercase tracking-[0.12em] text-muted-foreground">Library entries</span>
                <span className="text-xs text-muted-foreground">{filteredItems.length} shown</span>
              </div>
              <div className="max-h-[30rem] overflow-y-auto">
                {filteredItems.map((item) => (
                  <ModelListRow
                    key={item.id}
                    item={item}
                    selected={selectedItem?.id === item.id}
                    onSelect={() => setSelectedId(item.id)}
                    registerRef={(element) => {
                      if (element) itemRefs.current.set(item.id, element);
                      else itemRefs.current.delete(item.id);
                    }}
                  />
                ))}
                {filteredItems.length === 0 && (
                  <div className="px-4 py-10 text-center">
                    <p className="text-sm font-medium">No models match this view.</p>
                    <p className="mt-1 text-xs text-muted-foreground">Try another category or clear the search.</p>
                  </div>
                )}
              </div>
            </div>
            <div className="min-w-0 bg-muted/10">
              {selectedItem ? (
                <ModelDetails
                  item={selectedItem}
                  hfTokenSaved={hfTokenSaved}
                  onChatModelChange={onChatModelChange}
                  chatModel={chatModel}
                />
              ) : (
                <div className="grid min-h-[22rem] place-items-center px-6 text-center text-sm text-muted-foreground">Choose a model to see its details.</div>
              )}
            </div>
          </div>
        </div>
      </section>}

      <section aria-labelledby="model-defaults-heading" className="flex flex-col gap-4">
        <div>
          <h3 id="model-defaults-heading" className="text-lg font-semibold tracking-[-0.02em]">Workspace defaults</h3>
          <p className="mt-1 text-sm leading-relaxed text-muted-foreground">Defaults affect new work only. Existing chats and generations keep their selected model.</p>
        </div>
        <div className="divide-y rounded-xl border">
          <div className="grid gap-4 px-5 py-5 lg:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)] lg:items-start">
            <div>
              <p className="text-sm font-semibold">Default chat model</p>
              <p className="mt-1 text-sm text-muted-foreground">Only installed Ollama models appear in this menu.</p>
            </div>
            <div className="flex flex-col gap-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <InstalledModelPicker
                  kind="chat"
                  models={installedChatModels}
                  selectedKey={chatModel}
                  onSelectionChange={onChatModelChange}
                  helperText="This model is used when you start a new conversation."
                  loadError={null}
                  emptyMessage={isDesktop ? "No signed chat models are installed yet. Open Model Library to install one." : "No chat models are installed yet. Add one below."}
                  disabled={!settingsAvailable}
                  menuPlacement="below"
                  onManage={onNavigate ? () => onNavigate(isDesktop ? "/models" : "/settings?section=models") : undefined}
                />
                <Badge variant="secondary" className="font-mono text-xs">
                  {installedChatModels.some((model) => model.key === chatModel) || (models.kind === "chat" && models.status === "done")
                    ? "installed"
                    : initialChatModelInstalled || savedChatModel
                      ? "download needed"
                      : "not set"}
                </Badge>
              </div>
              {chatModel !== savedChatModel && (
                <p role="status" className="break-words text-sm text-muted-foreground">
                  Default after save: <span className="font-medium text-foreground" title={chatModel}>{shortChatModelLabel(chatModel) || "none"}</span>
                </p>
              )}
              {!isDesktop && <ChatModelInstall chatModel={chatModel} onChatModelChange={onChatModelChange} disabled={!settingsAvailable} />}
            </div>
          </div>
          <div className="grid gap-5 px-5 py-5 sm:grid-cols-2">
            <SettingsModelSelector
              kind="image"
              models={imageModels}
              selectedKey={imageModel}
              onSelectionChange={onImageModelChange}
              available={imageModelsAvailable}
              disabled={!settingsAvailable}
              onNavigate={onNavigate}
              isDesktop={isDesktop}
            />
            <SettingsModelSelector
              kind="video"
              models={videoModels}
              selectedKey={videoModel}
              onSelectionChange={onVideoModelChange}
              available={videoModelsAvailable}
              disabled={!settingsAvailable}
              onNavigate={onNavigate}
              isDesktop={isDesktop}
            />
          </div>
        </div>
      </section>

      <section aria-labelledby="download-access-heading" className="flex flex-col gap-4">
        <div>
          <h3 id="download-access-heading" className="text-lg font-semibold tracking-[-0.02em]">Download access</h3>
          <p id="hf-token-help" className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
            Only gated Hugging Face downloads need a token. Jinx uses it only for the declared model source and never for inference.
          </p>
        </div>
        {secureCredentialStore ? (
          <SecureHuggingFaceAccess saved={hfTokenSaved} onSavedChange={handleHfCredentialSavedChange} />
        ) : <div className="flex flex-col gap-3 rounded-xl border px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex min-w-0 items-start gap-3">
            <KeyRound className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
            <div>
              <Label htmlFor="hf-token" className="text-sm font-semibold">Hugging Face access token</Label>
              <p className="mt-1 text-sm text-muted-foreground">Used only when a model’s upstream terms require authenticated download.</p>
            </div>
          </div>
          <div className="w-full sm:max-w-sm">
            <Input
              id="hf-token"
              name="hf_token"
              type="password"
              value={hfToken}
              onChange={(event) => onHfTokenChange(event.target.value)}
              aria-describedby="hf-token-help"
              autoComplete="off"
              spellCheck={false}
              placeholder="hf_…"
              className="text-sm"
              disabled={!settingsAvailable}
            />
            <a href="https://huggingface.co/settings/tokens" target="_blank" rel="noreferrer" className="mt-2 inline-flex min-h-11 items-center text-sm font-medium text-primary underline-offset-4 hover:underline">
              Manage Hugging Face tokens <ExternalLink className="ml-1 size-3.5" aria-hidden="true" />
            </a>
          </div>
        </div>}
      </section>

    </div>
  );
}

export interface ModelLibraryWorkspaceProps {
  initialSettings: JinxSettings;
  settingsAvailable: boolean;
  installedChatModels: ModelInfo[];
  imageModels: ModelInfo[];
  imageModelsAvailable: boolean;
  imageLoras: JinxImageLoraInfo[];
  videoModels: ModelInfo[];
  videoModelsAvailable: boolean;
  onNavigate: (path: string) => void;
}

function settingsUpdateInput(settings: JinxSettings): JinxSettingsUpdate {
  return {
    name: settings.name,
    tagline: settings.tagline,
    systemPrompt: settings.systemPrompt,
    hfToken: settings.hfToken,
    chatModel: settings.chatModel,
    imageModel: settings.imageModel,
    videoModel: settings.videoModel,
    internetEnabled: settings.internetEnabled,
    mcpServers: settings.mcpServers,
    toolRouterModel: settings.toolRouterModel,
  };
}

/**
 * The desktop shell gives Model Library its own destination. Default changes
 * are still durable settings, but they save at the point of action because
 * this workspace is not wrapped by SettingsClient's form boundary.
 */
export function ModelLibraryWorkspace({
  initialSettings,
  settingsAvailable,
  installedChatModels,
  imageModels,
  imageModelsAvailable,
  imageLoras,
  videoModels,
  videoModelsAvailable,
  onNavigate,
}: ModelLibraryWorkspaceProps) {
  const client = useJinxClient();
  const [settings, setSettings] = useState(initialSettings);
  const [persistedSettings, setPersistedSettings] = useState(initialSettings);
  const [saveStatus, setSaveStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [saveError, setSaveError] = useState<string | null>(null);
  const settingsRef = useRef(initialSettings);
  const saveQueue = useRef(Promise.resolve());

  useEffect(() => {
    if (!settingsAvailable) return;
    let cancelled = false;
    void client.settings.get().then((next) => {
      if (cancelled) return;
      settingsRef.current = next;
      setSettings(next);
      setPersistedSettings(next);
    }).catch(() => {
      // The host bootstrap remains the best available snapshot when a
      // transient settings read fails.
    });
    return () => {
      cancelled = true;
    };
  }, [client, settingsAvailable]);

  const updateSetting = useCallback(<K extends keyof JinxSettingsUpdate>(key: K, value: JinxSettingsUpdate[K]) => {
    if (!settingsAvailable) return;
    const next = { ...settingsRef.current, [key]: value };
    settingsRef.current = next;
    setSettings(next);
    setSaveStatus("saving");
    setSaveError(null);
    saveQueue.current = saveQueue.current.catch(() => undefined).then(async () => {
      try {
        const saved = await client.settings.update(settingsUpdateInput(next));
        settingsRef.current = saved;
        setSettings(saved);
        setPersistedSettings(saved);
        setSaveStatus("saved");
      } catch (cause) {
        setSaveStatus("error");
        setSaveError(cause instanceof Error ? cause.message : "couldn't save the model default");
      }
    });
  }, [client, settingsAvailable]);

  return (
    <div className="mx-auto w-full max-w-[1200px] px-4 py-8 sm:px-6 lg:px-8">
      <div className="mb-6 flex flex-wrap items-start justify-between gap-3 border-b pb-5">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-[0.15em] text-muted-foreground">Local model operations</p>
          <h1 className="mt-2 text-2xl font-semibold tracking-[-0.03em]">Model Library</h1>
          <p className="mt-2 max-w-2xl text-sm leading-relaxed text-muted-foreground">Install verified models, connect files you already own, and keep model storage independent from the managed runtime.</p>
        </div>
        <div className="flex items-center gap-2 text-xs text-muted-foreground" role="status" aria-live="polite">
          {saveStatus === "saving" ? "Saving defaults…" : saveStatus === "saved" ? "Defaults saved" : saveStatus === "error" ? "Defaults need attention" : "Catalog and storage are local"}
        </div>
      </div>
      {saveError && <p role="alert" className="mb-5 rounded-lg border border-destructive/40 bg-destructive/5 px-3 py-2.5 text-sm text-destructive">{saveError}</p>}
      <ModelLibrary
        chatModel={settings.chatModel}
        savedChatModel={persistedSettings.chatModel}
        onChatModelChange={(value) => updateSetting("chatModel", value)}
        initialChatModelInstalled={installedChatModels.some((model) => model.key === settings.chatModel)}
        installedChatModels={installedChatModels}
        imageModel={settings.imageModel}
        onImageModelChange={(value) => updateSetting("imageModel", value)}
        imageModels={imageModels}
        imageModelsAvailable={imageModelsAvailable}
        videoModel={settings.videoModel}
        onVideoModelChange={(value) => updateSetting("videoModel", value)}
        videoModels={videoModels}
        videoModelsAvailable={videoModelsAvailable}
        hfToken={settings.hfToken}
        onHfTokenChange={(value) => updateSetting("hfToken", value)}
        settingsAvailable
        downloadKind={null}
        downloadKey={null}
        onNavigate={onNavigate}
        isDesktop
      />
      <LoraLibrarySettings initialLoras={imageLoras} />
    </div>
  );
}
