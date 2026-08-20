"use client";

import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { useSearchParams } from "next/navigation";
import QRCode from "qrcode";

import { ConfirmDialog } from "@/components/ConfirmDialog";
import { useGeneration } from "@/components/GenerationProvider";
import { InstalledModelPicker } from "@/components/InstalledModelPicker";
import { ProgressBar } from "@/components/ProgressBar";
import { SettingsSystemPanel } from "@/components/SettingsSystemPanel";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import type { ModelInfo, ModelKind } from "@/lib/api";

interface DeviceInfo {
  id: string;
  name: string;
  created_at: string;
  last_seen_at: string;
  revoked: boolean;
}

const DEVICE_POLL_MS = 3000;

function PairedDevicesSection() {
  const [devices, setDevices] = useState<DeviceInfo[] | null>(null);
  const [pairing, setPairing] = useState<{ code: string; expiresAt: string; qrDataUrl: string } | null>(null);
  const [pairingNetwork, setPairingNetwork] = useState<"lan" | "tailscale">("lan");
  const [error, setError] = useState<string | null>(null);
  const [pairingPending, setPairingPending] = useState(false);
  const [revokingId, setRevokingId] = useState<string | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<DeviceInfo | null>(null);
  const [revokedOpen, setRevokedOpen] = useState(false);

  async function refreshDevices(): Promise<DeviceInfo[] | null> {
    try {
      const res = await fetch("/api/devices");
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "couldn't load devices");
      setDevices(data.devices);
      return data.devices as DeviceInfo[];
    } catch (err) {
      setError(err instanceof Error ? err.message : "couldn't load devices");
      setDevices((current) => current ?? []);
      return null;
    }
  }

  useEffect(() => {
    let cancelled = false;
    async function loadDevices() {
      try {
        const res = await fetch("/api/devices");
        const data = await res.json();
        if (!res.ok) throw new Error(data.error ?? "couldn't load devices");
        if (!cancelled) setDevices(data.devices);
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "couldn't load devices");
          setDevices([]);
        }
      }
    }
    void loadDevices();
    return () => {
      cancelled = true;
    };
  }, []);

  // While a QR code is showing, poll for the moment a new device shows up
  // (the phone completing /api/pairing/complete) and dismiss the code once
  // pairing has actually succeeded rather than making the user close it.
  useEffect(() => {
    if (!pairing) return;
    const countAtStart = devices?.length ?? 0;
    const id = setInterval(() => {
      void refreshDevices().then((next) => {
        if (next && next.length > countAtStart) setPairing(null);
      });
    }, DEVICE_POLL_MS);
    return () => clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pairing]);

  useEffect(() => {
    if (!pairing) return;
    const remainingMs = new Date(pairing.expiresAt).getTime() - Date.now();
    const timeout = window.setTimeout(() => setPairing(null), Math.max(0, remainingMs));
    return () => window.clearTimeout(timeout);
  }, [pairing]);

  async function startPairing() {
    setError(null);
    setPairingPending(true);
    try {
      const res = await fetch("/api/pairing/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ network: pairingNetwork }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "couldn't start pairing");
      const payload = JSON.stringify({ host: data.host ?? window.location.origin, code: data.code });
      const qrDataUrl = await QRCode.toDataURL(payload, { margin: 1, width: 220 });
      setPairing({ code: data.code, expiresAt: data.expires_at, qrDataUrl });
    } catch (err) {
      setError(err instanceof Error ? err.message : "couldn't start pairing");
    } finally {
      setPairingPending(false);
    }
  }

  async function revoke(id: string) {
    setError(null);
    setRevokingId(id);
    try {
      const res = await fetch(`/api/devices/${id}`, { method: "DELETE" });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.error ?? "couldn't revoke device");
      }
      await refreshDevices();
      setRevokeTarget(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "couldn't revoke device");
    } finally {
      setRevokingId(null);
    }
  }

  const activeDevices = devices?.filter((device) => !device.revoked) ?? [];
  const revokedDevices = devices?.filter((device) => device.revoked) ?? [];

  return (
    <>
      <Card className="shrink-0 gap-0 overflow-hidden py-0">
        <div className="flex flex-wrap items-start justify-between gap-4 border-b px-5 py-5 sm:px-6">
          <div>
            <h2 className="font-display text-xl font-semibold tracking-[-0.02em]">Paired devices</h2>
            <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
              Connect the Jinx mobile app as a remote control. Your phone talks to this computer; the models stay here.
            </p>
          </div>
          <Badge variant="secondary" className="rounded-full px-2.5 py-1 font-mono text-xs">
            {activeDevices.length} {activeDevices.length === 1 ? "device" : "devices"} connected
          </Badge>
        </div>

        <div className="flex flex-col gap-5 p-5 sm:p-6">
          {!pairing && (
            <div className="flex flex-col items-start gap-3">
              <fieldset className="flex flex-col gap-2">
                <legend className="text-sm font-medium">Connection route</legend>
                <RadioGroup
                  value={pairingNetwork}
                  onValueChange={(value) => setPairingNetwork(value as "lan" | "tailscale")}
                  className="flex w-full max-w-xl flex-col gap-2 sm:flex-row"
                  aria-label="Connection route"
                >
                  <label className="flex min-h-11 flex-1 items-center gap-2 rounded-lg border px-3 text-sm font-medium transition-colors hover:bg-muted">
                    <RadioGroupItem value="lan" className="size-4 min-h-0 min-w-0" />
                    <span>Home Wi-Fi</span>
                  </label>
                  <label className="flex min-h-11 flex-1 items-center gap-2 rounded-lg border px-3 text-sm font-medium transition-colors hover:bg-muted">
                    <RadioGroupItem value="tailscale" className="size-4 min-h-0 min-w-0" />
                    <span>Remote (Tailscale)</span>
                  </label>
                </RadioGroup>
              </fieldset>
              <p className="max-w-md text-[13px] text-muted-foreground">
                {pairingNetwork === "tailscale"
                  ? "For connecting away from home. Your phone needs the Tailscale app installed and signed into the same tailnet as this computer first."
                  : "For a phone on the same Wi-Fi network as this computer."}
              </p>
              <Button type="button" variant="outline" onClick={() => void startPairing()} disabled={pairingPending}>
                {pairingPending ? "creating code…" : "show pairing code"}
              </Button>
            </div>
          )}

          {pairing && (
            <div
              role="status"
              aria-live="polite"
              className="flex max-w-full flex-col items-center gap-3 self-start rounded-lg border p-4"
            >
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={pairing.qrDataUrl}
                alt="Pairing QR code"
                width={220}
                height={220}
                className="max-w-full bg-white"
              />
              <p className="font-mono text-sm tracking-[0.18em]">{pairing.code}</p>
              <p className="text-center text-[13px] text-muted-foreground">
                expires{" "}
                <time dateTime={pairing.expiresAt}>{new Date(pairing.expiresAt).toLocaleTimeString()}</time>, waiting
                for scan…
              </p>
              <Button type="button" variant="outline" size="sm" onClick={() => setPairing(null)}>
                cancel pairing
              </Button>
            </div>
          )}

          {error && (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          )}

          <div className="flex flex-col border-t">
            {devices === null && (
              <p role="status" className="py-3 text-sm text-muted-foreground">
                loading devices…
              </p>
            )}
            {devices && devices.length === 0 && !error && (
              <p className="py-3 text-sm text-muted-foreground">no devices paired yet.</p>
            )}
            {activeDevices.map((device) => (
              <div key={device.id} className="flex items-center justify-between gap-3 border-b py-3">
                <div className="min-w-0 flex-1">
                  <span className="block break-words text-sm font-medium">{device.name}</span>
                  <span className="block text-[13px] text-muted-foreground">
                    last seen{" "}
                    <time dateTime={device.last_seen_at}>{new Date(device.last_seen_at).toLocaleString()}</time>
                  </span>
                </div>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => setRevokeTarget(device)}
                  disabled={revokingId === device.id}
                  className="shrink-0"
                >
                  {revokingId === device.id ? "revoking…" : "revoke"}
                </Button>
              </div>
            ))}

            {devices && activeDevices.length === 0 && devices.length > 0 && (
              <p className="py-3 text-sm text-muted-foreground">no active devices.</p>
            )}

            {revokedDevices.length > 0 && (
              <Accordion
                type="single"
                collapsible
                value={revokedOpen ? "revoked" : ""}
                onValueChange={(value) => setRevokedOpen(value === "revoked")}
              >
                <AccordionItem value="revoked" className="border-b-0 pt-3">
                  <AccordionTrigger className="text-muted-foreground hover:no-underline">
                    revoked devices ({revokedDevices.length})
                  </AccordionTrigger>
                  <AccordionContent>
                    <div className="divide-y border-t">
                      {revokedDevices.map((device) => (
                        <div key={device.id} className="min-w-0 py-3">
                          <span className="block break-words text-sm font-medium">{device.name}</span>
                          <span className="block text-[13px] text-muted-foreground">
                            last seen{" "}
                            <time dateTime={device.last_seen_at}>{new Date(device.last_seen_at).toLocaleString()}</time>
                          </span>
                        </div>
                      ))}
                    </div>
                  </AccordionContent>
                </AccordionItem>
              </Accordion>
            )}
          </div>
        </div>
      </Card>

      <ConfirmDialog
        open={revokeTarget !== null}
        title="revoke this device?"
        description={
          revokeTarget
            ? `${revokeTarget.name} will lose access immediately and must be paired again to reconnect.`
            : "This device will lose access immediately."
        }
        confirmLabel="revoke device"
        pending={revokeTarget !== null && revokingId === revokeTarget.id}
        onConfirm={() => {
          if (revokeTarget) void revoke(revokeTarget.id);
        }}
        onClose={() => setRevokeTarget(null)}
      />
    </>
  );
}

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

// Ollama tags pulled from Hugging Face carry the uploader ("hf.co/mradermacher/…")
// and GGUF quantization suffix ("…-GGUF:i1-Q4_K_M") — useful as the literal tag
// to pull/select, noisy as a display label since the quant/format is already
// shown separately via the model's hint. Plain Ollama tags (e.g. "qwen3.5:9b")
// are left untouched — their ":size" suffix is meaningful, not quant noise.
function shortChatModelLabel(tag: string): string {
  const friendly = CHAT_MODEL_FRIENDLY_NAMES[tag];
  if (friendly) return friendly;
  const hfMatch = /^hf\.co\/[^/]+\/(.+)$/i.exec(tag);
  if (!hfMatch) return tag;
  return hfMatch[1].replace(/-GGUF.*$/i, "").replace(/-i\d+$/i, "");
}

function licenseLabel(license: ModelInfo["license"]) {
  if (license === "gated-hf") return "Hugging Face token required";
  if (license === "gated-civitai") return "manual install only";
  return "open license";
}

function installedModelLabel(models: ModelInfo[], available: boolean) {
  if (!available) return "unavailable";
  if (models.length === 0) return "none configured";
  const installed = models.filter((model) => model.installed).length;
  return `${installed} of ${models.length} installed`;
}

function ModelCard({
  model,
  kind,
  hfTokenSaved,
  highlighted,
  registerRef,
}: {
  model: ModelInfo;
  kind: "image" | "video";
  hfTokenSaved: boolean;
  highlighted: boolean;
  registerRef: (el: HTMLDivElement | null) => void;
}) {
  const { models } = useGeneration();
  const isActiveJob = models.kind === kind && models.key === model.key;
  const downloading = isActiveJob && (models.status === "queued" || models.status === "running");
  const anotherDownloadRunning =
    !isActiveJob && (models.status === "queued" || models.status === "running");
  const installed = model.installed || (isActiveJob && models.status === "done");
  const canAutoDownload = model.downloadable && (model.license !== "gated-hf" || hfTokenSaved);

  return (
    <div
      ref={registerRef}
      className={cn(
        "flex scroll-mt-24 flex-col gap-2 px-1 py-4 text-sm first:pt-0 last:pb-0",
        highlighted && "rounded-lg bg-muted ring-2 ring-ring ring-offset-2 ring-offset-background",
      )}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="flex flex-col">
          <span className="font-medium">{model.label}</span>
          {model.hint && <span className="text-[13px] text-muted-foreground">{model.hint}</span>}
        </div>
        <Badge variant="secondary" className="shrink-0 rounded-full font-mono text-xs">
          {installed ? "installed" : "not installed"}
        </Badge>
      </div>

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-muted-foreground">
        {model.size_gb != null && <span>~{model.size_gb} GB</span>}
        <span>{licenseLabel(model.license)}</span>
      </div>

      <details className="group/technical mt-1 text-[13px] text-muted-foreground">
        <summary className="inline-flex min-h-11 cursor-pointer items-center rounded-md py-1 font-medium text-foreground underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-ring/50">
          Technical details
        </summary>
        <div className="mt-2 flex flex-col gap-2 rounded-lg bg-muted/60 p-3">
          <div>
            <span className="block font-mono text-[11px] uppercase tracking-wide text-muted-foreground">Model key</span>
            <code className="mt-1 block break-all font-mono text-xs text-foreground" title={model.key}>
              {model.key}
            </code>
          </div>
          {model.license_note && <p>{model.license_note}</p>}
          {model.source_url && (
            <a
              href={model.source_url}
              target="_blank"
              rel="noreferrer"
              className="font-medium text-primary hover:underline"
            >
              View model source
            </a>
          )}
        </div>
      </details>

      {!installed && model.downloadable && (
        <div className="mt-1 flex flex-col gap-1.5">
          {downloading ? (
            <>
              <ProgressBar progress={models.progress} label={`Downloading ${model.label}`} />
              <span role="status" aria-live="polite" className="font-mono text-xs text-muted-foreground">
                {models.status === "queued"
                  ? "queued…"
                  : models.progress != null
                    ? `${Math.round(models.progress * 100)}%`
                    : "downloading…"}
              </span>
            </>
          ) : (
            <Button
              type="button"
              size="sm"
              disabled={!canAutoDownload || anotherDownloadRunning}
              onClick={() => void models.start(kind, model.key)}
              className="self-start"
            >
              Download model
            </Button>
          )}
          {!canAutoDownload && model.license === "gated-hf" && (
            <p className="text-[13px] text-muted-foreground">add a Hugging Face token above to enable this download.</p>
          )}
          {anotherDownloadRunning && (
            <p className="text-[13px] text-muted-foreground">another model download is already in progress.</p>
          )}
          {isActiveJob && models.status === "error" && (
            <p role="alert" className="text-[13px] text-destructive">
              {models.error}
            </p>
          )}
        </div>
      )}

      {!installed && !model.downloadable && (
        <p className="text-[13px] text-muted-foreground">no automatic download for this one. see the notes above.</p>
      )}
    </div>
  );
}

function ChatModelSection({
  chatModel,
  savedChatModel,
  setChatModel,
  initialInstalled,
  installedChatModels,
  disabled,
}: {
  chatModel: string;
  savedChatModel: string;
  setChatModel: (v: string) => void;
  initialInstalled: boolean;
  installedChatModels: ModelInfo[];
  disabled: boolean;
}) {
  const { models } = useGeneration();
  const [tag, setTag] = useState(chatModel);
  const [pullOpen, setPullOpen] = useState(false);
  const isActiveJob = models.kind === "chat" && models.key === tag;
  const pulling = isActiveJob && (models.status === "queued" || models.status === "running");
  const anotherDownloadRunning =
    !isActiveJob && (models.status === "queued" || models.status === "running");
  const justPulled = isActiveJob && models.status === "done";
  const savedModelInstalled = initialInstalled || installedChatModels.some((model) => model.key === savedChatModel);
  const selectedModelInstalled = installedChatModels.some((model) => model.key === chatModel) || justPulled;

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium">Default for new chats</p>
          <p className="mt-1 text-sm text-muted-foreground">Only installed Ollama models appear in this menu.</p>
        </div>
        <Badge variant="secondary" className="rounded-full font-mono text-xs">
          {selectedModelInstalled ? "installed" : savedModelInstalled ? "download needed" : "not set"}
        </Badge>
      </div>

      <InstalledModelPicker
        kind="chat"
        models={installedChatModels}
        selectedKey={chatModel}
        onSelectionChange={setChatModel}
        helperText="This model is used when you start a new conversation."
        loadError={null}
        emptyMessage="No chat models are installed yet. Add one below."
        disabled={disabled}
        menuPlacement="below"
      />

      {chatModel !== savedChatModel && (
        <p role="status" className="break-words text-sm text-muted-foreground">
          default after save: <span className="font-medium text-foreground" title={chatModel}>{shortChatModelLabel(chatModel) || "none"}</span>
        </p>
      )}

      <Accordion type="single" collapsible value={pullOpen ? "pull" : ""} onValueChange={(value) => setPullOpen(value === "pull")} className="border-t pt-3">
        <AccordionItem value="pull" className="border-b-0">
          <AccordionTrigger className="py-2 text-sm hover:no-underline">Add another chat model</AccordionTrigger>
          <AccordionContent>
            <div className="flex flex-col gap-3 pt-2">
              <div>
                <Label htmlFor="chat-model-tag" className="font-display text-sm font-semibold">Ollama model tag</Label>
                <p id="chat-model-tag-help" className="mt-1 text-sm text-muted-foreground">Pull a model by its Ollama tag. Downloads stay on this computer.</p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Input id="chat-model-tag" name="chat_model_tag" type="text" value={tag} onChange={(e) => setTag(e.target.value)} placeholder="e.g. llama3.1:8b" autoComplete="off" spellCheck={false} disabled={disabled} aria-describedby="chat-model-tag-help" className="min-w-0 flex-1 text-[15px]" />
                <Button type="button" size="sm" disabled={disabled || pulling || anotherDownloadRunning || !tag.trim()} onClick={() => void models.start("chat", tag.trim())}>
                  {pulling ? "pulling…" : "Pull model"}
                </Button>
              </div>
              {anotherDownloadRunning && <p className="text-sm text-muted-foreground">another model download is already in progress.</p>}
              <div className="flex flex-wrap gap-2">
                {CHAT_MODEL_SUGGESTIONS.map((suggestion) => (
                  <Button key={suggestion} type="button" variant="outline" size="sm" title={suggestion} disabled={disabled} onClick={() => setTag(suggestion)} className="block max-w-[240px] truncate text-left font-normal">
                    {shortChatModelLabel(suggestion)}
                  </Button>
                ))}
              </div>
              {pulling && <div className="flex flex-col gap-1.5"><ProgressBar progress={models.progress} label={`Pulling ${tag}`} /><span role="status" aria-live="polite" className="break-words font-mono text-xs text-muted-foreground">{models.statusText ?? (models.status === "queued" ? "queued…" : "pulling…")}</span></div>}
              {isActiveJob && models.status === "error" && <p role="alert" className="text-sm text-destructive">{models.error}</p>}
              {justPulled && <div role="status" aria-live="polite" className="flex flex-wrap items-center gap-2"><p className="text-sm text-muted-foreground">Download complete.</p>{chatModel !== tag && <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={() => setChatModel(tag)}>Use as default</Button>}</div>}
            </div>
          </AccordionContent>
        </AccordionItem>
      </Accordion>
    </div>
  );
}

function SettingsModelSelector({
  kind,
  models,
  selectedKey,
  onSelectionChange,
  available,
  disabled,
}: {
  kind: "image" | "video";
  models: ModelInfo[];
  selectedKey: string;
  onSelectionChange: (key: string) => void;
  available: boolean;
  disabled: boolean;
}) {
  return (
    <div className="min-w-0">
      <div className="mb-2 flex items-center justify-between gap-3">
        <div>
          <p className="text-sm font-medium">Default {kind} model</p>
          <p className="mt-1 text-sm text-muted-foreground">Used when you open the {kind} workspace.</p>
        </div>
        <Badge variant="secondary" className="font-mono text-xs">{models.filter((model) => model.installed).length} installed</Badge>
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
      />
    </div>
  );
}

type SettingsSection = "assistant" | "models" | "devices";

const SETTINGS_SECTIONS: Array<{ id: SettingsSection; label: string; description: string }> = [
  { id: "assistant", label: "Behavior", description: "Prompt and context" },
  { id: "models", label: "Models", description: "Local chat and media models" },
  { id: "devices", label: "Devices", description: "Phone pairing and access" },
];

function isSettingsSection(value: string | null): value is SettingsSection {
  return value === "assistant" || value === "models" || value === "devices";
}

export function SettingsClient({
  initialName,
  initialTagline,
  initialSystemPrompt,
  initialHfToken,
  initialChatModel,
  initialImageModel,
  initialVideoModel,
  initialChatModelInstalled,
  installedChatModels,
  settingsAvailable,
  imageModels,
  imageModelsAvailable,
  videoModels,
  videoModelsAvailable,
}: {
  initialName: string;
  initialTagline: string;
  initialSystemPrompt: string;
  initialHfToken: string;
  initialChatModel: string;
  initialImageModel: string;
  initialVideoModel: string;
  initialChatModelInstalled: boolean;
  installedChatModels: ModelInfo[];
  settingsAvailable: boolean;
  imageModels: ModelInfo[];
  imageModelsAvailable: boolean;
  videoModels: ModelInfo[];
  videoModelsAvailable: boolean;
}) {
  const [name, setName] = useState(initialName);
  const [tagline, setTagline] = useState(initialTagline);
  const [systemPrompt, setSystemPrompt] = useState(initialSystemPrompt);
  const [hfToken, setHfToken] = useState(initialHfToken);
  const [chatModel, setChatModel] = useState(initialChatModel);
  const [imageModel, setImageModel] = useState(initialImageModel);
  const [videoModel, setVideoModel] = useState(initialVideoModel);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [persisted, setPersisted] = useState({
    name: initialName,
    tagline: initialTagline,
    systemPrompt: initialSystemPrompt,
    hfToken: initialHfToken,
    chatModel: initialChatModel,
    imageModel: initialImageModel,
    videoModel: initialVideoModel,
  });

  const isDirty = useMemo(
    () =>
      name !== persisted.name ||
      tagline !== persisted.tagline ||
      systemPrompt !== persisted.systemPrompt ||
      hfToken !== persisted.hfToken ||
      chatModel !== persisted.chatModel ||
      imageModel !== persisted.imageModel ||
      videoModel !== persisted.videoModel,
    [chatModel, hfToken, imageModel, name, persisted, systemPrompt, tagline, videoModel],
  );

  const searchParams = useSearchParams();
  const download = searchParams.get("download");
  const [downloadKind, downloadKey] = (download?.split(":") ?? [null, null]) as [ModelKind | null, string | null];
  const sectionParam = searchParams.get("section");
  const [activeSection, setActiveSection] = useState<SettingsSection>(() => {
    if (downloadKind) return "models";
    if (isSettingsSection(sectionParam)) return sectionParam;
    const hashSection = typeof window !== "undefined" ? window.location.hash.slice(1) : null;
    if (isSettingsSection(hashSection)) {
      return hashSection;
    }
    return "assistant";
  });

  const cardRefs = useRef(new Map<string, HTMLDivElement>());
  const [identityOpen, setIdentityOpen] = useState(false);
  const [imageModelsOpen, setImageModelsOpen] = useState(
    downloadKind === "image" || (imageModelsAvailable && imageModels.length > 0 && !imageModels.some((model) => model.installed)),
  );
  const [videoModelsOpen, setVideoModelsOpen] = useState(
    downloadKind === "video" || (videoModelsAvailable && videoModels.length > 0 && !videoModels.some((model) => model.installed)),
  );

  useEffect(() => {
    function syncSectionFromUrl() {
      const params = new URLSearchParams(window.location.search);
      const querySection = params.get("section");
      const hashSection = window.location.hash.slice(1);
      const nextSection = downloadKind
        ? "models"
        : isSettingsSection(querySection)
          ? querySection
          : isSettingsSection(hashSection)
            ? hashSection
            : "assistant";
      setActiveSection(nextSection);
    }

    syncSectionFromUrl();
    window.addEventListener("popstate", syncSectionFromUrl);
    window.addEventListener("hashchange", syncSectionFromUrl);
    return () => {
      window.removeEventListener("popstate", syncSectionFromUrl);
      window.removeEventListener("hashchange", syncSectionFromUrl);
    };
  }, [downloadKind]);

  useEffect(() => {
    if (activeSection !== "models" || !downloadKind || !downloadKey) return;
    const frame = window.requestAnimationFrame(() => {
      const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      cardRefs.current
        .get(`${downloadKind}:${downloadKey}`)
        ?.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "center" });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [activeSection, downloadKind, downloadKey]);

  useEffect(() => {
    if (!isDirty) return;
    function warnBeforeUnload(event: BeforeUnloadEvent) {
      event.preventDefault();
      event.returnValue = "";
    }
    window.addEventListener("beforeunload", warnBeforeUnload);
    return () => window.removeEventListener("beforeunload", warnBeforeUnload);
  }, [isDirty]);

  async function save() {
    if (!settingsAvailable) return;
    setPending(true);
    setError(null);
    setSaved(false);
    try {
      const res = await fetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name,
          tagline,
          system_prompt: systemPrompt,
          hf_token: hfToken,
          chat_model: chatModel,
          image_model: imageModel,
          video_model: videoModel,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "save failed");
      setName(data.name);
      setTagline(data.tagline);
      setSystemPrompt(data.system_prompt);
      setHfToken(data.hf_token);
      setChatModel(data.chat_model);
      setImageModel(data.image_model ?? imageModel);
      setVideoModel(data.video_model ?? videoModel);
      setPersisted({
        name: data.name,
        tagline: data.tagline,
        systemPrompt: data.system_prompt,
        hfToken: data.hf_token,
        chatModel: data.chat_model,
        imageModel: data.image_model ?? imageModel,
        videoModel: data.video_model ?? videoModel,
      });
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "save failed");
    } finally {
      setPending(false);
    }
  }

  function selectSection(section: SettingsSection) {
    setActiveSection(section);
    const url = new URL(window.location.href);
    url.searchParams.set("section", section);
    url.hash = "";
    window.history.replaceState(null, "", `${url.pathname}${url.search}`);
  }

  function handleTabKeyDown(event: KeyboardEvent<HTMLButtonElement>, section: SettingsSection) {
    const currentIndex = SETTINGS_SECTIONS.findIndex((item) => item.id === section);
    let nextIndex = currentIndex;
    if (event.key === "ArrowRight" || event.key === "ArrowDown") nextIndex = (currentIndex + 1) % SETTINGS_SECTIONS.length;
    if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
      nextIndex = (currentIndex - 1 + SETTINGS_SECTIONS.length) % SETTINGS_SECTIONS.length;
    }
    if (event.key === "Home") nextIndex = 0;
    if (event.key === "End") nextIndex = SETTINGS_SECTIONS.length - 1;
    if (nextIndex === currentIndex) return;
    event.preventDefault();
    const nextSection = SETTINGS_SECTIONS[nextIndex].id;
    selectSection(nextSection);
    window.requestAnimationFrame(() => document.getElementById(`${nextSection}-tab`)?.focus());
  }

  return (
    <div className="mx-auto flex w-full max-w-[1180px] flex-col gap-6 px-4 py-7 sm:px-7 sm:py-10">
      <header className="flex flex-wrap items-end justify-between gap-4 border-b pb-5">
        <div className="max-w-2xl">
          <h1 className="font-display text-3xl font-semibold tracking-[-0.04em] sm:text-4xl">Settings</h1>
          <p className="mt-2 max-w-xl text-sm leading-relaxed text-muted-foreground sm:text-base">
            Configure the local behavior, model defaults, and devices that can reach this computer.
          </p>
        </div>
        <p className="text-sm text-muted-foreground">Saved on this computer</p>
      </header>

      <nav
        aria-label="Settings sections"
        role="tablist"
        className="grid grid-cols-3 gap-1 rounded-lg bg-muted p-1 sm:flex sm:w-fit"
      >
        {SETTINGS_SECTIONS.map((section) => {
          const active = activeSection === section.id;
          return (
            <button
              key={section.id}
              id={`${section.id}-tab`}
              type="button"
              role="tab"
              aria-selected={active}
              aria-controls={section.id}
              tabIndex={active ? 0 : -1}
              onClick={() => selectSection(section.id)}
              onKeyDown={(event) => handleTabKeyDown(event, section.id)}
              className={cn(
                "flex min-h-11 flex-col items-center justify-center rounded-md px-3 py-1.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-ring/50 sm:min-w-32 sm:items-start sm:py-2",
                active ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
              )}
            >
              <span>{section.label}</span>
              <span className="hidden text-xs font-normal text-muted-foreground sm:block">{section.description}</span>
            </button>
          );
        })}
      </nav>

      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_18rem]">
        <div className="min-w-0">
          <form
            name="assistant-settings"
            className="min-w-0"
            onSubmit={(event) => {
              event.preventDefault();
              setSaved(false);
              void save();
            }}
          >
        <section
          id="assistant"
          role="tabpanel"
          aria-labelledby="assistant-tab"
          hidden={activeSection !== "assistant"}
          className="flex flex-col gap-5"
        >
          <Card className="gap-0 overflow-hidden py-0">
            <div className="border-b px-5 py-5 sm:px-6">
              <h2 className="font-display text-xl font-semibold tracking-[-0.02em]">Behavior</h2>
              <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
                Set the instructions and context that shape every new conversation. Identity details stay tucked away until you need them.
              </p>
            </div>

            {!settingsAvailable && (
              <p role="alert" className="border-b px-5 py-3 text-sm text-destructive sm:px-6">
                Couldn&rsquo;t load saved settings. Check that the local API is running, then refresh this page. Editing is
                disabled so blank fallback values cannot overwrite your configuration.
              </p>
            )}

            <fieldset disabled={!settingsAvailable} className="flex flex-col gap-6 p-5 disabled:opacity-60 sm:p-6">
              <div>
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <Label htmlFor="system-prompt" className="font-display text-base font-semibold">System prompt</Label>
                    <p id="system-prompt-help" className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
                      The most important behavior control. Add instructions for tone, boundaries, or role; leave it blank to use the model&rsquo;s natural behavior.
                    </p>
                  </div>
                  <Badge variant="secondary" className="rounded-full font-mono text-xs">{systemPrompt.trim() ? "configured" : "blank"}</Badge>
                </div>
                <Textarea
                  id="system-prompt"
                  name="system_prompt"
                  value={systemPrompt}
                  onChange={(event) => {
                    setSystemPrompt(event.target.value);
                    setSaved(false);
                  }}
                  rows={10}
                  autoComplete="off"
                  spellCheck={false}
                  aria-describedby="system-prompt-help"
                  className="mt-4 font-mono text-sm"
                />
              </div>

              <div className="rounded-lg border bg-muted/30 p-4">
                <h3 className="text-sm font-medium">Conversation context</h3>
                <p className="mt-1 text-sm leading-relaxed text-muted-foreground">
                  Personas, memories, and lorebooks are managed per conversation so different chats can keep different worlds and voices.
                </p>
                <a href="/chat" className="mt-3 inline-flex min-h-11 items-center text-sm font-medium text-primary underline-offset-4 hover:underline">
                  Open the chat context panel
                </a>
              </div>

              <Accordion type="single" collapsible value={identityOpen ? "identity" : ""} onValueChange={(value) => setIdentityOpen(value === "identity")} className="border-t pt-3">
                <AccordionItem value="identity" className="border-b-0">
                  <AccordionTrigger className="py-2 text-sm hover:no-underline">Assistant identity</AccordionTrigger>
                  <AccordionContent>
                    <div className="grid gap-5 pt-3 sm:grid-cols-2">
                      <div>
                        <Label htmlFor="assistant-name" className="mb-2 font-display text-sm font-semibold">Assistant name</Label>
                        <p id="assistant-name-help" className="mb-2 text-sm text-muted-foreground">Used when the prompt references <code>{"{{name}}"}</code>.</p>
                        <Input id="assistant-name" name="assistant_name" type="text" value={name} required aria-describedby="assistant-name-help" onChange={(event) => { setName(event.target.value); setSaved(false); }} autoComplete="off" className="text-[15px]" />
                      </div>
                      <div>
                        <Label htmlFor="assistant-tagline" className="mb-2 font-display text-sm font-semibold">Character tagline</Label>
                        <p id="assistant-tagline-help" className="mb-2 text-sm text-muted-foreground">A short line shown in the chat header.</p>
                        <Input id="assistant-tagline" name="assistant_tagline" type="text" value={tagline} maxLength={120} aria-describedby="assistant-tagline-help" onChange={(event) => { setTagline(event.target.value); setSaved(false); }} autoComplete="off" className="text-[15px]" />
                      </div>
                    </div>
                  </AccordionContent>
                </AccordionItem>
              </Accordion>
            </fieldset>
          </Card>
        </section>

        <section
          id="models"
          role="tabpanel"
          aria-labelledby="models-tab"
          hidden={activeSection !== "models"}
          className="flex flex-col gap-5"
        >
          <Card className="gap-0 overflow-hidden py-0">
            <div className="border-b px-5 py-5 sm:px-6">
              <h2 className="font-display text-xl font-semibold tracking-[-0.02em]">Models</h2>
              <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
                Choose the default chat model and manage the local image and video models available to Jinx.
              </p>
            </div>

            <div className="divide-y">
              <section aria-labelledby="chat-model-heading" className="p-5 sm:p-6">
                <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h3 id="chat-model-heading" className="font-display text-lg font-semibold tracking-[-0.015em]">
                      Chat
                    </h3>
                    <p className="mt-1 text-sm text-muted-foreground">Default model for new conversations.</p>
                  </div>
                </div>
                <ChatModelSection
                  chatModel={chatModel}
                  savedChatModel={persisted.chatModel}
                  setChatModel={(value) => {
                    setChatModel(value);
                    setSaved(false);
                  }}
                  initialInstalled={initialChatModelInstalled}
                  installedChatModels={installedChatModels}
                  disabled={!settingsAvailable}
                />
              </section>

              <section aria-labelledby="media-defaults-heading" className="p-5 sm:p-6">
                <div className="mb-4">
                  <h3 id="media-defaults-heading" className="font-display text-lg font-semibold tracking-[-0.015em]">Image and video defaults</h3>
                  <p className="mt-1 text-sm text-muted-foreground">Use the same installed-model menu in every workspace. Downloads are managed just below.</p>
                </div>
                <div className="grid gap-6 md:grid-cols-2">
                  <SettingsModelSelector
                    kind="image"
                    models={imageModels}
                    selectedKey={imageModel}
                    onSelectionChange={(value) => { setImageModel(value); setSaved(false); }}
                    available={imageModelsAvailable}
                    disabled={!settingsAvailable}
                  />
                  <SettingsModelSelector
                    kind="video"
                    models={videoModels}
                    selectedKey={videoModel}
                    onSelectionChange={(value) => { setVideoModel(value); setSaved(false); }}
                    available={videoModelsAvailable}
                    disabled={!settingsAvailable}
                  />
                </div>
              </section>

              <section aria-labelledby="download-access-heading" className="px-5 py-5 sm:px-6">
                <div className="max-w-2xl">
                  <h3 id="download-access-heading" className="font-display text-base font-semibold">
                    Download access
                  </h3>
                  <p id="hf-token-help" className="mt-1 text-sm text-muted-foreground">
                    A Hugging Face token is only needed for gated downloads such as Flux. Save it before starting a gated download. Get one at{" "}
                    <a
                      href="https://huggingface.co/settings/tokens"
                      target="_blank"
                      rel="noreferrer"
                      className="font-medium text-primary hover:underline"
                    >
                      huggingface.co/settings/tokens
                    </a>
                    .
                  </p>
                  <Input
                    id="hf-token"
                    name="hf_token"
                    type="password"
                    value={hfToken}
                    onChange={(event) => {
                      setHfToken(event.target.value);
                      setSaved(false);
                    }}
                    aria-describedby="hf-token-help"
                    autoComplete="off"
                    spellCheck={false}
                    placeholder="hf_…"
                    className="mt-3 max-w-xl text-[15px]"
                    disabled={!settingsAvailable}
                  />
                </div>
              </section>

              <Accordion
                type="single"
                collapsible
                value={imageModelsOpen ? "image" : ""}
                onValueChange={(value) => setImageModelsOpen(value === "image")}
                className="px-5 sm:px-6"
              >
                <AccordionItem value="image" className="border-b-0">
                  <AccordionTrigger className="py-4 hover:no-underline">
                    <span className="flex w-full items-center justify-between gap-3">
                      <span>
                        <span className="block font-display text-base font-semibold">Image models</span>
                        <span className="mt-1 block text-sm font-normal text-muted-foreground">Optional models for image generation.</span>
                      </span>
                      <Badge variant="secondary" className="rounded-full font-mono text-xs">
                        {installedModelLabel(imageModels, imageModelsAvailable)}
                      </Badge>
                    </span>
                  </AccordionTrigger>
                  <AccordionContent>
                    {!imageModelsAvailable ? (
                      <p role="alert" className="py-3 text-sm text-destructive">
                        Image models are unavailable. Check the local API, then refresh.
                      </p>
                    ) : (
                      <div className="divide-y border-t">
                        {imageModels.map((modelInfo) => (
                          <ModelCard
                            key={modelInfo.key}
                            model={modelInfo}
                            kind="image"
                            hfTokenSaved={!!persisted.hfToken.trim()}
                            highlighted={downloadKind === "image" && downloadKey === modelInfo.key}
                            registerRef={(element) => {
                              if (element) cardRefs.current.set(`image:${modelInfo.key}`, element);
                              else cardRefs.current.delete(`image:${modelInfo.key}`);
                            }}
                          />
                        ))}
                        {imageModels.length === 0 && <p className="py-3 text-sm text-muted-foreground">No image models configured.</p>}
                      </div>
                    )}
                  </AccordionContent>
                </AccordionItem>
              </Accordion>

              <Accordion
                type="single"
                collapsible
                value={videoModelsOpen ? "video" : ""}
                onValueChange={(value) => setVideoModelsOpen(value === "video")}
                className="px-5 sm:px-6"
              >
                <AccordionItem value="video" className="border-b-0">
                  <AccordionTrigger className="py-4 hover:no-underline">
                    <span className="flex w-full items-center justify-between gap-3">
                      <span>
                        <span className="block font-display text-base font-semibold">Video models</span>
                        <span className="mt-1 block text-sm font-normal text-muted-foreground">Optional models for video generation.</span>
                      </span>
                      <Badge variant="secondary" className="rounded-full font-mono text-xs">
                        {installedModelLabel(videoModels, videoModelsAvailable)}
                      </Badge>
                    </span>
                  </AccordionTrigger>
                  <AccordionContent>
                    {!videoModelsAvailable ? (
                      <p role="alert" className="py-3 text-sm text-destructive">
                        Video models are unavailable. Check the local API, then refresh.
                      </p>
                    ) : (
                      <div className="divide-y border-t">
                        {videoModels.map((modelInfo) => (
                          <ModelCard
                            key={modelInfo.key}
                            model={modelInfo}
                            kind="video"
                            hfTokenSaved={!!persisted.hfToken.trim()}
                            highlighted={downloadKind === "video" && downloadKey === modelInfo.key}
                            registerRef={(element) => {
                              if (element) cardRefs.current.set(`video:${modelInfo.key}`, element);
                              else cardRefs.current.delete(`video:${modelInfo.key}`);
                            }}
                          />
                        ))}
                        {videoModels.length === 0 && <p className="py-3 text-sm text-muted-foreground">No video models configured.</p>}
                      </div>
                    )}
                  </AccordionContent>
                </AccordionItem>
              </Accordion>
            </div>
          </Card>
        </section>

        {(isDirty || error || saved) && (
          <div className="sticky bottom-4 z-20 mt-5 flex flex-col gap-3 rounded-xl border bg-card p-3 shadow-md ring-1 ring-foreground/10 sm:flex-row sm:items-center sm:justify-between">
            <div aria-live="polite" className="min-w-0 text-sm text-muted-foreground">
              {error ? (
                <p role="alert" className="text-destructive">
                  {error}
                </p>
              ) : saved ? (
                <p role="status">All changes saved.</p>
              ) : (
                <p role="status">You have unsaved changes.</p>
              )}
            </div>
            <Button type="submit" disabled={pending || !settingsAvailable || !isDirty} className="shrink-0">
              {pending ? "Saving…" : "Save changes"}
            </Button>
          </div>
        )}
          </form>

          <section
            id="devices"
            role="tabpanel"
            aria-labelledby="devices-tab"
            hidden={activeSection !== "devices"}
            className="flex flex-col gap-5"
          >
            <PairedDevicesSection />
          </section>
        </div>

        <SettingsSystemPanel
          installedChatModels={installedChatModels.length}
          imageModelCount={imageModels.length}
          installedImageModels={imageModels.filter((model) => model.installed).length}
          videoModelCount={videoModels.length}
          installedVideoModels={videoModels.filter((model) => model.installed).length}
        />
      </div>
    </div>
  );
}
