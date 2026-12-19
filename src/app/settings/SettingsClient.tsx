"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Activity, Bot, Cpu, Globe2, Plus, Search, SlidersHorizontal, Smartphone, Trash2 } from "lucide-react";
import QRCode from "qrcode";
import { useEffect, useMemo, useRef, useState } from "react";

import { ConfirmDialog } from "@/components/ConfirmDialog";
import { useGeneration } from "@/components/GenerationProvider";
import { InstalledModelPicker } from "@/components/InstalledModelPicker";
import { ProgressBar } from "@/components/ProgressBar";
import { SettingsSystemPanel } from "@/components/SettingsSystemPanel";
import { CharacterSettings } from "./CharacterSettings";
import { LoraLibrarySettings } from "./LoraLibrarySettings";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Textarea } from "@/components/ui/textarea";
import { Switch } from "@/components/ui/switch";
import { cn } from "@/lib/utils";
import type { CharacterInfo, ImageLoraInfo, McpServerConfig, ModelInfo, ModelKind } from "@/lib/api";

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
      <div className="divide-y rounded-xl border">
        <div className="flex flex-wrap items-start justify-between gap-4 px-5 py-5 sm:px-6">
          <div>
            <h3 className="text-base font-semibold">Pair a phone</h3>
            <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
              Connect the Jinx mobile app as a remote control. Your phone talks to this computer; the models stay here.
            </p>
          </div>
          <Badge variant="secondary" className="rounded-full px-2.5 py-1 font-mono text-xs">
            {activeDevices.length} {activeDevices.length === 1 ? "device" : "devices"} connected
          </Badge>
        </div>

        <div className="flex flex-col gap-5 px-5 py-5 sm:px-6">
          {!pairing && (
            <div className="flex flex-col items-start gap-3">
              <fieldset className="flex flex-col gap-2">
                <legend className="text-sm font-medium">Connection route</legend>
                <RadioGroup
                  value={pairingNetwork}
                  onValueChange={(value) => setPairingNetwork(value as "lan" | "tailscale")}
                  className="grid w-full max-w-xl gap-2 sm:grid-cols-2"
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
      </div>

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
        "flex scroll-mt-24 flex-col gap-2 border-b py-5 text-sm last:border-b-0",
        highlighted && "rounded-lg bg-muted/50 px-3 ring-2 ring-ring ring-offset-2 ring-offset-background",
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

type SettingsSection = "general" | "characters" | "internet" | "models" | "devices" | "system";

const SETTINGS_SECTIONS: Array<{
  id: SettingsSection;
  label: string;
  description: string;
  Icon: typeof SlidersHorizontal;
}> = [
  { id: "general", label: "General", description: "Assistant behavior", Icon: SlidersHorizontal },
  { id: "characters", label: "Characters", description: "Agents, memory, and lore", Icon: Bot },
  { id: "internet", label: "Internet", description: "Web browsing and MCP servers", Icon: Globe2 },
  { id: "models", label: "Models", description: "Chat, image, and video", Icon: Cpu },
  { id: "devices", label: "Devices", description: "Pairing and access", Icon: Smartphone },
  { id: "system", label: "System", description: "Services and GPU", Icon: Activity },
];

function normalizeSettingsSection(value: string | null): SettingsSection | null {
  if (value === "assistant" || value === "general") return "general";
  if (value === "characters" || value === "internet" || value === "models" || value === "devices" || value === "system") return value;
  return null;
}

export function SettingsClient({
  initialName,
  initialTagline,
  initialSystemPrompt,
  initialHfToken,
  initialChatModel,
  initialImageModel,
  initialVideoModel,
  initialInternetEnabled,
  initialMcpServers,
  initialToolRouterModel,
  initialChatModelInstalled,
  installedChatModels,
  settingsAvailable,
  imageModels,
  imageModelsAvailable,
  imageLoras,
  videoModels,
  videoModelsAvailable,
  initialCharacters,
  initialDefaultCharacterId,
  charactersAvailable,
}: {
  initialName: string;
  initialTagline: string;
  initialSystemPrompt: string;
  initialHfToken: string;
  initialChatModel: string;
  initialImageModel: string;
  initialVideoModel: string;
  initialInternetEnabled: boolean;
  initialMcpServers: McpServerConfig[];
  initialToolRouterModel: string;
  initialChatModelInstalled: boolean;
  installedChatModels: ModelInfo[];
  settingsAvailable: boolean;
  imageModels: ModelInfo[];
  imageModelsAvailable: boolean;
  imageLoras: ImageLoraInfo[];
  videoModels: ModelInfo[];
  videoModelsAvailable: boolean;
  initialCharacters: CharacterInfo[];
  initialDefaultCharacterId: string | null;
  charactersAvailable: boolean;
}) {
  const [name, setName] = useState(initialName);
  const [tagline, setTagline] = useState(initialTagline);
  const [systemPrompt, setSystemPrompt] = useState(initialSystemPrompt);
  const [hfToken, setHfToken] = useState(initialHfToken);
  const [chatModel, setChatModel] = useState(initialChatModel);
  const [imageModel, setImageModel] = useState(initialImageModel);
  const [videoModel, setVideoModel] = useState(initialVideoModel);
  const [internetEnabled, setInternetEnabled] = useState(initialInternetEnabled);
  const [mcpServers, setMcpServers] = useState<McpServerConfig[]>(initialMcpServers);
  const [toolRouterModel, setToolRouterModel] = useState(initialToolRouterModel);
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
    internetEnabled: initialInternetEnabled,
    mcpServers: initialMcpServers,
    toolRouterModel: initialToolRouterModel,
  });

  const isDirty = useMemo(
    () =>
      name !== persisted.name ||
      tagline !== persisted.tagline ||
      systemPrompt !== persisted.systemPrompt ||
      hfToken !== persisted.hfToken ||
      chatModel !== persisted.chatModel ||
      imageModel !== persisted.imageModel ||
      videoModel !== persisted.videoModel ||
      internetEnabled !== persisted.internetEnabled ||
      toolRouterModel !== persisted.toolRouterModel ||
      JSON.stringify(mcpServers) !== JSON.stringify(persisted.mcpServers),
    [chatModel, hfToken, imageModel, internetEnabled, mcpServers, name, persisted, systemPrompt, tagline, toolRouterModel, videoModel],
  );

  const router = useRouter();
  const searchParams = useSearchParams();
  const download = searchParams.get("download");
  const [downloadKind, downloadKey] = (download?.split(":") ?? [null, null]) as [ModelKind | null, string | null];
  const sectionParam = searchParams.get("section");
  const [activeSection, setActiveSection] = useState<SettingsSection>(() => {
    if (downloadKind) return "models";
    const querySection = normalizeSettingsSection(sectionParam);
    if (querySection) return querySection;
    const hashSection = typeof window !== "undefined" ? window.location.hash.slice(1) : null;
    const normalizedHash = normalizeSettingsSection(hashSection);
    if (normalizedHash) return normalizedHash;
    return "general";
  });

  const cardRefs = useRef(new Map<string, HTMLDivElement>());
  const [settingsSearch, setSettingsSearch] = useState("");

  useEffect(() => {
    function syncSectionFromUrl() {
      const params = new URLSearchParams(window.location.search);
      const querySection = params.get("section");
      const hashSection = window.location.hash.slice(1);
      const normalizedQuery = normalizeSettingsSection(querySection);
      const normalizedHash = normalizeSettingsSection(hashSection);
      const nextSection = downloadKind
        ? "models"
        : normalizedQuery
          ? normalizedQuery
          : normalizedHash
            ? normalizedHash
            : "general";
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
          internet_enabled: internetEnabled,
          mcp_servers: mcpServers,
          tool_router_model: toolRouterModel,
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
      setInternetEnabled(data.internet_enabled === true);
      setMcpServers(Array.isArray(data.mcp_servers) ? data.mcp_servers : mcpServers);
      setToolRouterModel(data.tool_router_model ?? toolRouterModel);
      setPersisted({
        name: data.name,
        tagline: data.tagline,
        systemPrompt: data.system_prompt,
        hfToken: data.hf_token,
        chatModel: data.chat_model,
        imageModel: data.image_model ?? imageModel,
        videoModel: data.video_model ?? videoModel,
        internetEnabled: data.internet_enabled === true,
        mcpServers: Array.isArray(data.mcp_servers) ? data.mcp_servers : mcpServers,
        toolRouterModel: data.tool_router_model ?? toolRouterModel,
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

  const visibleSections = useMemo(() => {
    const query = settingsSearch.trim().toLowerCase();
    if (!query) return SETTINGS_SECTIONS;
    return SETTINGS_SECTIONS.filter(
      (section) => `${section.label} ${section.description}`.toLowerCase().includes(query),
    );
  }, [settingsSearch]);
  const activeSectionDetails = SETTINGS_SECTIONS.find((section) => section.id === activeSection) ?? SETTINGS_SECTIONS[0];

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) router.push("/chat");
      }}
    >
      <DialogContent
        overlayClassName="bg-black/75 supports-backdrop-filter:backdrop-blur-[2px]"
        className="flex h-[min(900px,calc(100dvh-2rem))] max-h-[calc(100dvh-2rem)] w-[min(1500px,calc(100vw-2rem))] max-w-none flex-col overflow-hidden rounded-2xl border bg-background p-0 shadow-2xl sm:max-w-[1500px] sm:flex-row"
      >
        <DialogTitle className="sr-only">Settings</DialogTitle>
        <DialogDescription className="sr-only">
          Configure Jinx behavior, character agents, local models, paired devices, and system status.
        </DialogDescription>

        <div className="flex min-h-0 flex-1 flex-col sm:flex-row">
          <aside className="min-h-0 max-h-[15rem] shrink-0 border-b bg-muted/20 sm:h-full sm:max-h-none sm:w-[240px] sm:border-b-0 sm:border-r">
            <div className="flex h-full flex-col p-4 sm:p-6">
              <div className="mb-5">
                <h1 className="text-lg font-semibold tracking-[-0.02em]">Settings</h1>
                <p className="mt-1 text-sm text-muted-foreground">Jinx on this computer</p>
              </div>

              <div className="relative">
                <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
                <Input
                  value={settingsSearch}
                  onChange={(event) => setSettingsSearch(event.target.value)}
                  placeholder="Search settings…"
                  aria-label="Search settings"
                  className="h-10 rounded-lg pl-9"
                />
              </div>

              <nav aria-label="Settings sections" className="app-horizontal-scroll mt-5 flex gap-1 overflow-x-auto pb-1 sm:flex-col sm:overflow-visible sm:pb-0">
                {visibleSections.map(({ id, label, Icon }) => {
                  const active = activeSection === id;
                  return (
                    <Button
                      key={id}
                      type="button"
                      variant={active ? "secondary" : "ghost"}
                      size="sm"
                      aria-current={active ? "page" : undefined}
                      onClick={() => selectSection(id)}
                      className="shrink-0 justify-start gap-3 rounded-lg px-3 text-left font-medium sm:w-full"
                    >
                      <Icon className={cn("size-[18px] shrink-0", active ? "text-foreground" : "text-muted-foreground")} />
                      <span className="truncate">{label}</span>
                    </Button>
                  );
                })}
              </nav>

              {visibleSections.length === 0 && <p className="mt-4 text-sm text-muted-foreground">No settings match “{settingsSearch}”.</p>}
              <p className="mt-auto hidden border-t pt-4 text-xs leading-relaxed text-muted-foreground sm:block">
                Changes are saved locally on this computer.
              </p>
            </div>
          </aside>

          <section aria-labelledby="settings-section-heading" className="min-h-0 min-w-0 flex-1 overflow-y-auto">
            <div className="mx-auto w-full max-w-[1080px] px-5 py-8 pr-16 sm:px-10 sm:py-12 sm:pr-20">
              <div className="mb-8">
                <h2 id="settings-section-heading" className="text-[30px] font-semibold tracking-[-0.035em]">{activeSectionDetails.label}</h2>
                <p className="mt-2 max-w-2xl text-base leading-relaxed text-muted-foreground">{activeSectionDetails.description}</p>
              </div>

          <form
            name="assistant-settings"
            className="min-w-0"
            onSubmit={(event) => {
              event.preventDefault();
              setSaved(false);
              void save();
            }}
          >
            {!settingsAvailable && (
              <div role="alert" className="mb-6 rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive">
                Couldn&rsquo;t load saved settings. Check that the local API is running, then refresh this page. Editing is disabled so blank fallback values cannot overwrite your configuration.
              </div>
            )}
        {activeSection === "general" && (
          <section id="general" aria-labelledby="general-content-heading">
            <h3 id="general-content-heading" className="mb-3 text-lg font-semibold tracking-[-0.02em]">Behavior</h3>
            <fieldset disabled={!settingsAvailable} className="disabled:opacity-60">
              <div className="divide-y rounded-xl border">
                <div className="grid gap-4 px-5 py-6 sm:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)] sm:items-start">
                  <div>
                    <Label htmlFor="system-prompt" className="text-sm font-semibold">System prompt</Label>
                    <p id="system-prompt-help" className="mt-1 max-w-sm text-sm leading-relaxed text-muted-foreground">
                      Instructions that shape every new conversation. Leave it blank to use the model&rsquo;s natural behavior.
                    </p>
                  </div>
                  <Textarea
                    id="system-prompt"
                    name="system_prompt"
                    value={systemPrompt}
                    onChange={(event) => {
                      setSystemPrompt(event.target.value);
                      setSaved(false);
                    }}
                    rows={9}
                    autoComplete="off"
                    spellCheck={false}
                    aria-describedby="system-prompt-help"
                    className="min-h-40 font-mono text-sm"
                  />
                </div>

                <div className="flex flex-col gap-3 px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
                  <div>
                    <h4 className="text-sm font-semibold">Prompt status</h4>
                    <p className="mt-1 text-sm text-muted-foreground">
                      This setting is optional. A blank prompt keeps the selected model&rsquo;s default behavior.
                    </p>
                  </div>
                  <Badge variant="secondary" className="w-fit font-mono text-xs">
                    {systemPrompt.trim() ? "configured" : "using model default"}
                  </Badge>
                </div>
              </div>
            </fieldset>
          </section>
        )}

        {activeSection === "internet" && (
          <section id="internet" aria-labelledby="internet-content-heading">
            <h3 id="internet-content-heading" className="mb-3 text-lg font-semibold tracking-[-0.02em]">Connection</h3>
            <fieldset disabled={!settingsAvailable} className="space-y-8 disabled:opacity-60">
              <div className="divide-y rounded-xl border">
                <div className="flex flex-col gap-4 px-5 py-6 sm:flex-row sm:items-center sm:justify-between">
                  <div>
                    <Label htmlFor="internet-enabled" className="text-sm font-semibold">Allow internet access by default</Label>
                    <p className="mt-1 max-w-xl text-sm leading-relaxed text-muted-foreground">
                      Lets chats search and read web pages and use enabled MCP servers. Inference still runs only through your local Ollama model.
                    </p>
                  </div>
                  <Switch
                    id="internet-enabled"
                    checked={internetEnabled}
                    onCheckedChange={(checked) => {
                      setInternetEnabled(checked);
                      setSaved(false);
                    }}
                    aria-label="Allow internet access by default"
                  />
                </div>
                <div className="px-5 py-4 text-sm text-muted-foreground">
                  Existing chats inherit this setting unless you override a conversation from its <span className="font-medium text-foreground">+</span> menu.
                </div>
              </div>

              <div>
                <div className="mb-3">
                  <h3 className="text-lg font-semibold tracking-[-0.02em]">Tool router</h3>
                  <p className="mt-1 max-w-xl text-sm leading-relaxed text-muted-foreground">
                    Used behind the scenes when the selected chat model cannot call tools itself.
                  </p>
                </div>
                <div className="rounded-xl border px-5 py-5">
                  <InstalledModelPicker
                    kind="chat"
                    models={installedChatModels.filter((model) => model.capabilities.includes("tools"))}
                    selectedKey={toolRouterModel}
                    onSelectionChange={(key) => {
                      setToolRouterModel(key);
                      setSaved(false);
                    }}
                    helperText="Only installed Ollama models with native tool support appear here."
                    loadError={null}
                    emptyMessage="No installed model supports tool calling."
                    disabled={!settingsAvailable}
                    menuPlacement="below"
                  />
                </div>
              </div>

              <div>
                <div className="mb-3 flex flex-wrap items-end justify-between gap-3">
                  <div>
                    <h3 className="text-lg font-semibold tracking-[-0.02em]">MCP servers</h3>
                    <p className="mt-1 max-w-xl text-sm leading-relaxed text-muted-foreground">
                      Connect Streamable HTTP MCP endpoints. Their tools become available only in internet-enabled chats.
                    </p>
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => {
                      setMcpServers((current) => [...current, { name: "", url: "", enabled: true }]);
                      setSaved(false);
                    }}
                  >
                    <Plus /> Add server
                  </Button>
                </div>
                <div className="divide-y rounded-xl border">
                  {mcpServers.map((server, index) => (
                    <div key={`mcp-server-${index}`} className="grid gap-4 px-5 py-5 sm:grid-cols-[minmax(10rem,0.7fr)_minmax(16rem,1.3fr)_auto_auto] sm:items-end">
                      <div className="space-y-2">
                        <Label htmlFor={`mcp-name-${index}`}>Name</Label>
                        <Input
                          id={`mcp-name-${index}`}
                          value={server.name}
                          placeholder="My MCP server"
                          onChange={(event) => {
                            const name = event.target.value;
                            setMcpServers((current) => current.map((item, itemIndex) => itemIndex === index ? { ...item, name } : item));
                            setSaved(false);
                          }}
                        />
                      </div>
                      <div className="space-y-2">
                        <Label htmlFor={`mcp-url-${index}`}>Endpoint URL</Label>
                        <Input
                          id={`mcp-url-${index}`}
                          value={server.url}
                          type="url"
                          placeholder="http://127.0.0.1:8001/mcp"
                          onChange={(event) => {
                            const url = event.target.value;
                            setMcpServers((current) => current.map((item, itemIndex) => itemIndex === index ? { ...item, url } : item));
                            setSaved(false);
                          }}
                        />
                      </div>
                      <div className="flex h-10 items-center gap-2">
                        <Switch
                          checked={server.enabled}
                          onCheckedChange={(enabled) => {
                            setMcpServers((current) => current.map((item, itemIndex) => itemIndex === index ? { ...item, enabled } : item));
                            setSaved(false);
                          }}
                          aria-label={`${server.name || "MCP server"} enabled`}
                        />
                        <span className="text-sm text-muted-foreground">Enabled</span>
                      </div>
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        aria-label={`Remove ${server.name || "MCP server"}`}
                        onClick={() => {
                          setMcpServers((current) => current.filter((_, itemIndex) => itemIndex !== index));
                          setSaved(false);
                        }}
                      >
                        <Trash2 />
                      </Button>
                    </div>
                  ))}
                  {mcpServers.length === 0 && (
                    <p className="px-5 py-6 text-sm text-muted-foreground">No MCP servers configured. Web search and page reading still work when internet access is enabled.</p>
                  )}
                </div>
              </div>
            </fieldset>
          </section>
        )}

        {activeSection === "models" && (
          <section id="models" aria-labelledby="models-content-heading">
            <h3 id="models-content-heading" className="sr-only">Model defaults and downloads</h3>
            <fieldset disabled={!settingsAvailable} className="disabled:opacity-60">
              <div className="divide-y rounded-xl border">
                <div className="grid gap-4 px-5 py-6 lg:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)] lg:items-start">
                  <div>
                    <h4 className="text-sm font-semibold">Default chat model</h4>
                    <p className="mt-1 max-w-sm text-sm leading-relaxed text-muted-foreground">Used for new conversations. Existing chats keep their selected model.</p>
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
                </div>

                <div className="px-5 py-6">
                  <div className="mb-4">
                    <h4 className="text-sm font-semibold">Default image and video models</h4>
                    <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">The same installed-model selector is used in each workspace. Downloadable models are listed below.</p>
                  </div>
                  <div className="divide-y border-t">
                    <div className="grid gap-4 py-4 sm:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)] sm:items-center">
                      <div>
                        <h5 className="text-sm font-medium">Image model</h5>
                        <p className="mt-1 text-sm text-muted-foreground">Used when you open Images.</p>
                      </div>
                      <SettingsModelSelector
                        kind="image"
                        models={imageModels}
                        selectedKey={imageModel}
                        onSelectionChange={(value) => {
                          setImageModel(value);
                          setSaved(false);
                        }}
                        available={imageModelsAvailable}
                        disabled={!settingsAvailable}
                      />
                    </div>
                    <div className="grid gap-4 py-4 sm:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)] sm:items-center">
                      <div>
                        <h5 className="text-sm font-medium">Video model</h5>
                        <p className="mt-1 text-sm text-muted-foreground">Used when you open Video.</p>
                      </div>
                      <SettingsModelSelector
                        kind="video"
                        models={videoModels}
                        selectedKey={videoModel}
                        onSelectionChange={(value) => {
                          setVideoModel(value);
                          setSaved(false);
                        }}
                        available={videoModelsAvailable}
                        disabled={!settingsAvailable}
                      />
                    </div>
                  </div>
                </div>

                <div className="grid gap-4 px-5 py-6 sm:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)] sm:items-start">
                  <div>
                    <h4 className="text-sm font-semibold">Download access</h4>
                    <p id="hf-token-help" className="mt-1 max-w-sm text-sm leading-relaxed text-muted-foreground">Only gated Hugging Face downloads need a token. It stays on this computer.</p>
                  </div>
                  <div>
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
                      className="text-sm"
                      disabled={!settingsAvailable}
                    />
                    <a href="https://huggingface.co/settings/tokens" target="_blank" rel="noreferrer" className="mt-2 inline-flex min-h-11 items-center text-sm font-medium text-primary underline-offset-4 hover:underline">
                      Manage Hugging Face tokens
                    </a>
                  </div>
                </div>
              </div>
            </fieldset>

            <div className="mt-10">
              <div className="flex flex-wrap items-end justify-between gap-3 border-b pb-3">
                <div>
                  <h4 className="text-base font-semibold">Image models</h4>
                  <p className="mt-1 text-sm text-muted-foreground">Installed and downloadable models for Images.</p>
                </div>
                <Badge variant="secondary" className="font-mono text-xs">{installedModelLabel(imageModels, imageModelsAvailable)}</Badge>
              </div>
              {!imageModelsAvailable ? (
                <p role="alert" className="border-b py-4 text-sm text-destructive">Image models are unavailable. Check the local API, then refresh.</p>
              ) : (
                <div className="rounded-xl border px-5">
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
                  {imageModels.length === 0 && <p className="border-b py-4 text-sm text-muted-foreground">No image models configured.</p>}
                </div>
              )}
            </div>

            <LoraLibrarySettings initialLoras={imageLoras} />

            <div className="mt-10">
              <div className="flex flex-wrap items-end justify-between gap-3 border-b pb-3">
                <div>
                  <h4 className="text-base font-semibold">Video models</h4>
                  <p className="mt-1 text-sm text-muted-foreground">Installed and downloadable models for Video.</p>
                </div>
                <Badge variant="secondary" className="font-mono text-xs">{installedModelLabel(videoModels, videoModelsAvailable)}</Badge>
              </div>
              {!videoModelsAvailable ? (
                <p role="alert" className="border-b py-4 text-sm text-destructive">Video models are unavailable. Check the local API, then refresh.</p>
              ) : (
                <div className="rounded-xl border px-5">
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
                  {videoModels.length === 0 && <p className="border-b py-4 text-sm text-muted-foreground">No video models configured.</p>}
                </div>
              )}
            </div>
          </section>
        )}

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

          {activeSection === "characters" && (
            <section id="characters" aria-label="Character agents">
              <CharacterSettings
                initialCharacters={initialCharacters}
                initialDefaultCharacterId={initialDefaultCharacterId}
                charactersAvailable={charactersAvailable}
                installedChatModels={installedChatModels}
                imageModels={imageModels}
                imageLoras={imageLoras}
                mcpServers={mcpServers}
                assistantName={name}
              />
            </section>
          )}

          {activeSection === "devices" && (
            <section id="devices" aria-labelledby="devices-heading" className="flex flex-col gap-5">
              <h3 id="devices-heading" className="sr-only">Paired devices</h3>
            <PairedDevicesSection />
            </section>
          )}

          {activeSection === "system" && (
            <section aria-labelledby="system-heading">
              <h3 id="system-heading" className="sr-only">Local system status</h3>
              <SettingsSystemPanel
                installedChatModels={installedChatModels.length}
                imageModelCount={imageModels.length}
                installedImageModels={imageModels.filter((model) => model.installed).length}
                videoModelCount={videoModels.length}
                installedVideoModels={videoModels.filter((model) => model.installed).length}
              />
            </section>
          )}
              </div>
          </section>
        </div>
      </DialogContent>
    </Dialog>
  );
}
