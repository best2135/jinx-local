"use client";

import {
  Activity,
  Check,
  CircleAlert,
  CircleX,
  Download,
  ExternalLink,
  RefreshCw,
  ShieldCheck,
  Wrench,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { useJinxClient } from "@/components/JinxClientProvider";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import type {
  DesktopCapabilityName,
  DesktopCapabilityStatus,
  DesktopComponentName,
  DesktopComponentStatus,
  DiagnosticAction,
  DiagnosticsSnapshot,
} from "@/lib/jinx-client/types";

const COMPONENT_LABELS: Record<DesktopComponentName, string> = {
  api: "Jinx API",
  ollama: "Ollama",
  comfyui: "ComfyUI",
};

const CAPABILITY_LABELS: Record<DesktopCapabilityName, string> = {
  chat: "Chat",
  image: "Image Studio",
  video: "Video",
};

const ISSUE_URL = "https://github.com/best2135/jinx-local/issues/new";

type BundleState = "idle" | "creating" | "saved" | "error";

export interface DiagnosticsClientProps {
  /** Desktop supplies a native, user-reviewed JSON save boundary. */
  nativeSaveSupportBundle?: () => Promise<boolean>;
}

function statusLabel(status: DesktopComponentStatus | DesktopCapabilityStatus) {
  if (status === "healthy" || status === "supported") return "ready";
  if (status === "degraded" || status === "limited") return "limited";
  return "unavailable";
}

function StatusIcon({ status }: { status: DesktopComponentStatus | DesktopCapabilityStatus }) {
  if (status === "healthy" || status === "supported") {
    return <Check aria-hidden="true" className="size-4 text-foreground" />;
  }
  if (status === "degraded" || status === "limited") {
    return <CircleAlert aria-hidden="true" className="size-4 text-muted-foreground" />;
  }
  return <CircleX aria-hidden="true" className="size-4 text-destructive" />;
}

function StatusBadge({ status }: { status: DesktopComponentStatus | DesktopCapabilityStatus }) {
  const label = statusLabel(status);
  return (
    <Badge
      variant={label === "unavailable" ? "destructive" : "outline"}
      className="shrink-0 gap-1.5 rounded-full px-2.5 py-1 font-mono text-[11px] uppercase tracking-[0.08em]"
    >
      <StatusIcon status={status} />
      {label}
    </Badge>
  );
}

function hasDegradedState(snapshot: DiagnosticsSnapshot) {
  return (
    Object.values(snapshot.handshake.components).some((component) => component.status !== "healthy") ||
    Object.values(snapshot.handshake.capabilities).some((capability) => capability.status !== "supported")
  );
}

function actionReason(action: DiagnosticAction) {
  return action.status === "unavailable"
    ? action.reason ?? "This repair is not available in the current runtime."
    : action.description;
}

function formatVram(megabytes: number) {
  return `${(megabytes / 1024).toFixed(1)} GB`;
}

export function DiagnosticsClient({ nativeSaveSupportBundle }: DiagnosticsClientProps = {}) {
  const client = useJinxClient();
  const [snapshot, setSnapshot] = useState<DiagnosticsSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [bundleState, setBundleState] = useState<BundleState>("idle");
  const [bundleError, setBundleError] = useState<string | null>(null);

  const loadDiagnostics = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setSnapshot(await client.diagnostics.get());
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't read local diagnostics");
    } finally {
      setLoading(false);
    }
  }, [client]);

  useEffect(() => {
    async function initialLoad() {
      await loadDiagnostics();
    }
    void initialLoad();
  }, [loadDiagnostics]);

  const phase = useMemo(() => {
    if (!snapshot) return loading ? "loading" : "error";
    if (error) return "error";
    return hasDegradedState(snapshot) ? "degraded" : "ready";
  }, [error, loading, snapshot]);

  async function createSupportBundle() {
    const previousBundleState = bundleState;
    const previousBundleError = bundleError;
    setBundleState("creating");
    setBundleError(null);
    try {
      if (nativeSaveSupportBundle) {
        const saved = await nativeSaveSupportBundle();
        if (!saved) {
          setBundleState(previousBundleState);
          setBundleError(previousBundleError);
          return;
        }
        setBundleState("saved");
        return;
      }
      const blob = await client.diagnostics.createSupportBundle();
      if (!blob.size) throw new Error("the support bundle was empty");
      const url = window.URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "jinx-support-bundle.zip";
      anchor.rel = "noopener";
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => window.URL.revokeObjectURL(url), 0);
      setBundleState("saved");
    } catch (cause) {
      setBundleState("error");
      setBundleError(cause instanceof Error ? cause.message : "couldn't create a support bundle");
    }
  }

  const components = snapshot
    ? (Object.entries(snapshot.handshake.components) as [DesktopComponentName, DiagnosticsSnapshot["handshake"]["components"][DesktopComponentName]][])
    : [];
  const capabilities = snapshot
    ? (Object.entries(snapshot.handshake.capabilities) as [DesktopCapabilityName, DiagnosticsSnapshot["handshake"]["capabilities"][DesktopCapabilityName]][])
    : [];

  return (
    <div className="app-page mx-auto flex w-full max-w-[1080px] flex-col gap-8 px-4 py-8 sm:px-6 lg:px-8">
      <header className="flex flex-col gap-3">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="font-mono text-[11px] uppercase tracking-[0.18em] text-muted-foreground">Local runtime</p>
            <h1 className="mt-2 font-display text-3xl font-medium tracking-[-0.03em] sm:text-4xl">Diagnostics</h1>
            <p className="mt-3 max-w-2xl text-sm leading-relaxed text-muted-foreground">
              Understand what is ready on this computer, what needs attention, and which repairs are actually available.
            </p>
          </div>
          <div className="flex items-center gap-2" aria-live="polite">
            <Activity aria-hidden="true" className="size-4 text-muted-foreground" />
            <span className="text-sm font-medium">
              {phase === "loading" && "checking local runtime…"}
              {phase === "ready" && "local runtime ready"}
              {phase === "degraded" && "attention needed"}
              {phase === "error" && "diagnostics unavailable"}
            </span>
          </div>
        </div>
        <Separator />
      </header>

      {phase === "loading" && (
        <section role="status" aria-busy="true" className="flex items-center gap-3 rounded-xl border px-5 py-6">
          <RefreshCw aria-hidden="true" className="size-4 animate-spin text-muted-foreground" />
          <div>
            <h2 className="font-medium">Checking local runtime</h2>
            <p className="mt-1 text-sm text-muted-foreground">Reading the versioned handshake and service health.</p>
          </div>
        </section>
      )}

      {error && (
        <section role="alert" className="flex flex-col gap-4 rounded-xl border border-destructive/40 bg-destructive/5 px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex gap-3">
            <CircleX aria-hidden="true" className="mt-0.5 size-5 shrink-0 text-destructive" />
            <div>
              <h2 className="font-medium">Couldn’t refresh diagnostics</h2>
              <p className="mt-1 break-words text-sm text-muted-foreground">{error}</p>
              {snapshot && <p className="mt-2 text-xs text-muted-foreground">The last successful snapshot remains below for review.</p>}
            </div>
          </div>
          <Button type="button" variant="outline" onClick={() => void loadDiagnostics()} disabled={loading} className="shrink-0">
            <RefreshCw aria-hidden="true" className="size-4" />
            Check again
          </Button>
        </section>
      )}

      {snapshot && (
        <>
          <section aria-labelledby="runtime-status-heading" className="rounded-xl border">
            <div className="flex flex-wrap items-start justify-between gap-4 px-5 py-5 sm:px-6">
              <div>
                <h2 id="runtime-status-heading" className="text-lg font-medium">Runtime status</h2>
                <p className="mt-1 text-sm text-muted-foreground">
                  Handshake v{snapshot.handshake.contract_version} · API {snapshot.handshake.api_version} · manifest {snapshot.handshake.runtime_manifest_version}
                </p>
              </div>
              <Button type="button" variant="outline" onClick={() => void loadDiagnostics()} disabled={loading}>
                <RefreshCw aria-hidden="true" className={loading ? "size-4 animate-spin" : "size-4"} />
                {loading ? "Checking…" : "Check again"}
              </Button>
            </div>
            <div className="divide-y border-t">
              {components.map(([name, component]) => (
                <div key={name} className="flex flex-col gap-3 px-5 py-4 sm:flex-row sm:items-center sm:justify-between sm:px-6">
                  <div className="flex min-w-0 items-start gap-3">
                    <span className="mt-0.5 grid size-7 shrink-0 place-items-center rounded-full border" aria-hidden="true">
                      <StatusIcon status={component.status} />
                    </span>
                    <div className="min-w-0">
                      <h3 className="font-medium">{COMPONENT_LABELS[name]}</h3>
                      <p className="mt-1 break-words text-sm text-muted-foreground">
                        {component.detail ?? "Responding to the local API."}
                      </p>
                    </div>
                  </div>
                  <StatusBadge status={component.status} />
                </div>
              ))}
            </div>
          </section>

          <section aria-labelledby="capabilities-heading" className="rounded-xl border">
            <div className="px-5 py-5 sm:px-6">
              <h2 id="capabilities-heading" className="text-lg font-medium">Capabilities</h2>
              <p className="mt-1 text-sm text-muted-foreground">Each workspace is reported independently so a limited service does not hide what still works.</p>
            </div>
            <div className="grid divide-y border-t sm:grid-cols-3 sm:divide-x sm:divide-y-0">
              {capabilities.map(([name, capability]) => (
                <div key={name} className="flex flex-col gap-3 px-5 py-4 sm:px-6">
                  <div className="flex items-center justify-between gap-3">
                    <h3 className="font-medium">{CAPABILITY_LABELS[name]}</h3>
                    <StatusBadge status={capability.status} />
                  </div>
                  <p className="text-sm leading-relaxed text-muted-foreground">
                    {capability.reason ?? (capability.status === "supported" ? "Available on this runtime." : "This capability needs attention.")}
                  </p>
                </div>
              ))}
            </div>
          </section>

          <section aria-labelledby="host-signals-heading" className="rounded-xl border">
            <div className="px-5 py-5 sm:px-6">
              <h2 id="host-signals-heading" className="text-lg font-medium">Host signals</h2>
              <p className="mt-1 text-sm text-muted-foreground">Read-only GPU telemetry and local service reachability. These checks do not inspect your files.</p>
            </div>
            <div className="grid divide-y border-t sm:grid-cols-2 sm:divide-x sm:divide-y-0">
              <div className="px-5 py-4 sm:px-6">
                <h3 className="text-sm font-medium">GPU</h3>
                {snapshot.health.gpu.length === 0 ? (
                  <p className="mt-2 text-sm leading-relaxed text-muted-foreground">No NVIDIA telemetry is available. Capability status above remains authoritative.</p>
                ) : (
                  <ul className="mt-3 divide-y">
                    {snapshot.health.gpu.map((gpu) => (
                      <li key={gpu.index} className="flex flex-col gap-1 py-2 first:pt-0 last:pb-0 text-sm">
                        <span className="font-medium">{gpu.name}</span>
                        <span className="text-muted-foreground">
                          {gpu.utilization_pct}% busy · {formatVram(gpu.vram_used_mb)} / {formatVram(gpu.vram_total_mb)} VRAM · {gpu.temp_c}°C
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <div className="px-5 py-4 sm:px-6">
                <h3 className="text-sm font-medium">Local services</h3>
                <ul className="mt-3 divide-y">
                  {snapshot.health.services.map((service) => (
                    <li key={service.name} className="flex items-center justify-between gap-3 py-2 first:pt-0 last:pb-0 text-sm">
                      <span className="min-w-0 truncate font-medium">{service.name}</span>
                      <StatusBadge status={service.status} />
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          </section>

          <section aria-labelledby="next-actions-heading" className="rounded-xl border">
            <div className="flex items-start gap-3 px-5 py-5 sm:px-6">
              <Wrench aria-hidden="true" className="mt-0.5 size-5 text-muted-foreground" />
              <div>
                <h2 id="next-actions-heading" className="text-lg font-medium">Next actions</h2>
                <p className="mt-1 text-sm text-muted-foreground">Repairs are scoped to one component. Unavailable actions stay visible so the limitation is clear.</p>
              </div>
            </div>
            <div className="divide-y border-t">
              {snapshot.actions.map((action) => (
                <div key={action.id} className="flex flex-col gap-3 px-5 py-4 sm:flex-row sm:items-center sm:justify-between sm:px-6">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="font-medium">{action.label}</h3>
                      <Badge variant={action.status === "supported" ? "outline" : "secondary"} className="rounded-full font-mono text-[10px] uppercase tracking-[0.08em]">
                        {action.status}
                      </Badge>
                    </div>
                    <p className="mt-1 break-words text-sm text-muted-foreground">{actionReason(action)}</p>
                  </div>
                  {action.id === "retry-health" && action.status === "supported" ? (
                    <Button type="button" variant="outline" onClick={() => void loadDiagnostics()} disabled={loading} className="shrink-0">
                      <RefreshCw aria-hidden="true" className={loading ? "size-4 animate-spin" : "size-4"} />
                      Check again
                    </Button>
                  ) : (
                    <span className="shrink-0 text-xs font-medium text-muted-foreground">unavailable here</span>
                  )}
                </div>
              ))}
            </div>
          </section>

          <section aria-labelledby="failures-heading" className="rounded-xl border">
            <div className="flex items-start gap-3 px-5 py-5 sm:px-6">
              <CircleAlert aria-hidden="true" className="mt-0.5 size-5 text-muted-foreground" />
              <div>
                <h2 id="failures-heading" className="text-lg font-medium">Recent runtime failures</h2>
                <p className="mt-1 text-sm text-muted-foreground">Only bounded, sanitized job summaries are shown. Prompts, conversations, and media are not collected.</p>
              </div>
            </div>
            <div className="border-t px-5 py-4 sm:px-6">
              {snapshot.failures.length === 0 ? (
                <p className="text-sm text-muted-foreground">No recent runtime failures were recorded.</p>
              ) : (
                <ul className="divide-y">
                  {snapshot.failures.map((failure) => (
                    <li key={failure.id} className="flex flex-col gap-1 py-3 first:pt-0 last:pb-0">
                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
                        <span className="font-medium">{failure.kind}</span>
                        <span className="font-mono text-[11px] uppercase tracking-[0.08em] text-muted-foreground">{failure.status}</span>
                        <time dateTime={failure.occurred_at} className="text-xs text-muted-foreground">{failure.occurred_at}</time>
                      </div>
                      <p className="break-words text-sm text-muted-foreground">{failure.message}</p>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>

          <section aria-labelledby="support-heading" className="rounded-xl border">
            <div className="flex flex-col gap-5 px-5 py-5 sm:px-6">
              <div className="flex items-start gap-3">
                <ShieldCheck aria-hidden="true" className="mt-0.5 size-5 text-muted-foreground" />
                <div>
                  <h2 id="support-heading" className="text-lg font-medium">Help without automatic uploads</h2>
                  <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
                    {nativeSaveSupportBundle
                      ? "Review the contents below, then choose where to save a sanitized JSON snapshot. Nothing leaves this computer."
                      : "Create a local ZIP you can review before sharing. It contains the handshake, hardware/service health, and sanitized failure summaries only."}
                  </p>
                </div>
              </div>
              <div className="grid gap-4 rounded-lg bg-muted/50 px-4 py-4 text-sm sm:grid-cols-2">
                <div>
                  <p className="font-medium text-foreground">Included</p>
                  <ul className="mt-2 list-inside list-disc space-y-1 text-muted-foreground">
                    <li>App and runtime contract versions</li>
                    <li>Component and capability status</li>
                    <li>Bounded, redacted error and log summaries</li>
                  </ul>
                </div>
                <div>
                  <p className="font-medium text-foreground">Never included</p>
                  <ul className="mt-2 list-inside list-disc space-y-1 text-muted-foreground">
                    <li>Credentials, tokens, or secrets</li>
                    <li>Prompts, conversations, media, or attachments</li>
                    <li>Model weights, databases, or absolute paths</li>
                  </ul>
                </div>
              </div>
              <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
                <Button type="button" onClick={() => void createSupportBundle()} disabled={bundleState === "creating"}>
                  <Download aria-hidden="true" className="size-4" />
                  {bundleState === "creating" ? "Preparing bundle…" : nativeSaveSupportBundle ? "Save support bundle" : "Create support bundle"}
                </Button>
                <a
                  href={ISSUE_URL}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex min-h-11 items-center justify-center gap-2 rounded-md px-3 text-sm font-medium underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  Report an issue
                  <ExternalLink aria-hidden="true" className="size-3.5" />
                </a>
              </div>
              {bundleState === "saved" && <p role="status" className="text-sm text-muted-foreground">The support bundle was saved. Review it before sharing.</p>}
              {bundleState === "error" && <p role="alert" className="break-words text-sm text-destructive">{bundleError ?? "couldn't create a support bundle"}</p>}
            </div>
          </section>

          <footer className="flex flex-wrap gap-x-5 gap-y-2 text-xs text-muted-foreground">
            <span>{snapshot.system.os} {snapshot.system.os_release}</span>
            <span>Python {snapshot.system.python}</span>
            <span>{snapshot.system.gpu_count} {snapshot.system.gpu_count === 1 ? "GPU" : "GPUs"} detected</span>
            <span>Checked {snapshot.collected_at}</span>
          </footer>
        </>
      )}
    </div>
  );
}
