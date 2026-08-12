"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import QRCode from "qrcode";

import { ConfirmDialog } from "@/components/ConfirmDialog";
import { useGeneration } from "@/components/GenerationProvider";
import { ProgressBar } from "@/components/ProgressBar";
import { Badge, InlineNotice, PageHeader } from "@/components/ui/Primitives";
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
  const [error, setError] = useState<string | null>(null);
  const [pairingPending, setPairingPending] = useState(false);
  const [revokingId, setRevokingId] = useState<string | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<DeviceInfo | null>(null);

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
      const res = await fetch("/api/pairing/start", { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "couldn't start pairing");
      const payload = JSON.stringify({ host: window.location.origin, code: data.code });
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
      <section id="devices" className="settings-section scroll-mt-16">
        <div className="settings-section__header flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="settings-section__index">03</p>
            <h2 className="section-title mt-2">Devices</h2>
            <p className="mt-1 max-w-2xl text-sm text-text-secondary">
              Use the Jinx mobile app as a remote control. Your phone talks to this computer; the models stay here.
            </p>
          </div>
          <Badge>
            {activeDevices.length} {activeDevices.length === 1 ? "device" : "devices"} connected
          </Badge>
        </div>

        <div className="settings-section__body flex flex-col gap-5">

          {!pairing && (
            <button
              type="button"
              onClick={() => void startPairing()}
              disabled={pairingPending}
              className="btn btn--secondary self-start"
            >
              {pairingPending ? "Creating code…" : "Show pairing code"}
            </button>
          )}

          {pairing && (
            <div
              role="status"
              aria-live="polite"
              className="flex max-w-full flex-col items-center gap-3 self-start rounded-md border border-border-strong bg-surface-raised p-4"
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
              <p className="text-center text-[13px] text-text-secondary">
                Expires{" "}
                <time dateTime={pairing.expiresAt}>{new Date(pairing.expiresAt).toLocaleTimeString()}</time>, waiting
                 for scan…
              </p>
              <button type="button" onClick={() => setPairing(null)} className="btn btn--outline btn--sm">
                 Cancel pairing
              </button>
            </div>
          )}

          {error && <InlineNotice tone="danger">{error}</InlineNotice>}

          <div className="flex flex-col border-t border-border-subtle">
            {devices === null && (
              <p role="status" className="py-3 text-sm text-text-secondary">
                 Loading devices…
              </p>
            )}
            {devices && devices.length === 0 && !error && (
              <p className="py-3 text-sm text-text-secondary">No devices paired yet.</p>
            )}
            {activeDevices.map((device) => (
              <div key={device.id} className="flex items-center justify-between gap-3 border-b border-border-subtle py-3">
                <div className="min-w-0 flex-1">
                  <span className="block break-words text-sm font-medium">{device.name}</span>
                  <span className="block text-[13px] text-text-secondary">
                    Last seen{" "}
                    <time dateTime={device.last_seen_at}>{new Date(device.last_seen_at).toLocaleString()}</time>
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => setRevokeTarget(device)}
                  disabled={revokingId === device.id}
                  className="btn btn--outline btn--sm shrink-0"
                >
                   {revokingId === device.id ? "Revoking…" : "Revoke"}
                </button>
              </div>
            ))}

            {devices && activeDevices.length === 0 && devices.length > 0 && (
              <p className="py-3 text-sm text-text-secondary">No active devices.</p>
            )}

            {revokedDevices.length > 0 && (
              <details className="disclosure pt-1">
                <summary className="text-sm font-medium text-text-secondary hover:text-text-primary">
                  Revoked devices ({revokedDevices.length})
                </summary>
                <div className="divide-y divide-border-subtle border-t border-border-subtle">
                  {revokedDevices.map((device) => (
                    <div key={device.id} className="min-w-0 py-3">
                      <span className="block break-words text-sm font-medium">{device.name}</span>
                      <span className="block text-[13px] text-text-secondary">
                        Last seen{" "}
                        <time dateTime={device.last_seen_at}>{new Date(device.last_seen_at).toLocaleString()}</time>
                      </span>
                    </div>
                  ))}
                </div>
              </details>
            )}
          </div>
        </div>
      </section>

      <ConfirmDialog
        open={revokeTarget !== null}
        title="Revoke this device?"
        description={
          revokeTarget
            ? `${revokeTarget.name} will lose access immediately and must be paired again to reconnect.`
            : "This device will lose access immediately."
        }
        confirmLabel="Revoke device"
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
      className={
        "flex scroll-mt-24 flex-col gap-2 py-4 text-sm first:pt-0 last:pb-0 " +
        (highlighted ? "rounded-md bg-surface-selected px-3 ring-2 ring-focus ring-offset-2 ring-offset-canvas" : "")
      }
    >
      <div className="flex items-start justify-between gap-3">
        <div className="flex flex-col">
          <span className="font-medium">{model.label}</span>
          {model.hint && <span className="text-[13px] text-text-secondary">{model.hint}</span>}
        </div>
        <Badge tone={installed ? "success" : "neutral"}>{installed ? "Installed" : "Not installed"}</Badge>
      </div>

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-text-secondary">
        {model.size_gb != null && <span>~{model.size_gb} GB</span>}
        <span>{licenseLabel(model.license)}</span>
        {model.source_url && (
          <a
            href={model.source_url}
            target="_blank"
            rel="noreferrer"
            className="font-medium text-accent hover:underline"
          >
            source
          </a>
        )}
      </div>

      {model.license_note && <p className="text-[13px] text-text-secondary">{model.license_note}</p>}

      {!installed && model.downloadable && (
        <div className="mt-1 flex flex-col gap-1.5">
          {downloading ? (
            <>
              <ProgressBar progress={models.progress} label={`Downloading ${model.label}`} />
              <span role="status" aria-live="polite" className="mono-label">
                {models.status === "queued"
                  ? "queued…"
                  : models.progress != null
                    ? `${Math.round(models.progress * 100)}%`
                    : "downloading…"}
              </span>
            </>
          ) : (
            <button
              type="button"
              disabled={!canAutoDownload || anotherDownloadRunning}
              onClick={() => void models.start(kind, model.key)}
              className="btn btn--secondary btn--sm self-start"
            >
              Download
            </button>
          )}
          {!canAutoDownload && model.license === "gated-hf" && (
            <p className="text-[13px] text-text-secondary">Add a Hugging Face token above to enable this download.</p>
          )}
          {anotherDownloadRunning && (
            <p className="text-[13px] text-text-secondary">Another model download is already in progress.</p>
          )}
          {isActiveJob && models.status === "error" && (
            <p role="alert" className="text-[13px] text-danger">
              {models.error}
            </p>
          )}
        </div>
      )}

      {!installed && !model.downloadable && (
        <p className="text-[13px] text-text-secondary">No automatic download for this model. See its notes above.</p>
      )}
    </div>
  );
}

function ChatModelSection({
  chatModel,
  savedChatModel,
  setChatModel,
  initialInstalled,
  disabled,
}: {
  chatModel: string;
  savedChatModel: string;
  setChatModel: (v: string) => void;
  initialInstalled: boolean;
  disabled: boolean;
}) {
  const { models } = useGeneration();
  const [tag, setTag] = useState(chatModel);
  const isActiveJob = models.kind === "chat" && models.key === tag;
  const pulling = isActiveJob && (models.status === "queued" || models.status === "running");
  const anotherDownloadRunning =
    !isActiveJob && (models.status === "queued" || models.status === "running");
  const justPulled = isActiveJob && models.status === "done";
  const savedModelInstalled =
    initialInstalled ||
    (models.kind === "chat" && models.key === savedChatModel && models.status === "done");

  return (
    <div className="flex flex-col gap-3">
      <p className="min-w-0 break-words text-sm text-text-secondary">
        New chats will use:{" "}
        <span className="font-mono text-text-primary">{savedChatModel || "none set"}</span>{" "}
        <Badge tone={savedModelInstalled ? "success" : "warning"}>{savedModelInstalled ? "Installed" : "Not installed"}</Badge>
      </p>

      {chatModel !== savedChatModel && (
        <p role="status" className="break-words text-sm text-text-secondary">
          Default after save: <span className="font-mono text-text-primary">{chatModel}</span>
        </p>
      )}

      <div>
        <label htmlFor="chat-model-tag" className="field-label">
          Install a chat model
        </label>
        <p id="chat-model-tag-help" className="field-description">
          Type an Ollama model tag, or choose a suggestion below.
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <input
          id="chat-model-tag"
          name="chat_model_tag"
          type="text"
          value={tag}
          onChange={(e) => setTag(e.target.value)}
          placeholder="Example: llama3.1:8b…"
          autoComplete="off"
          spellCheck={false}
          disabled={disabled}
          aria-describedby="chat-model-tag-help"
          className="field-control min-w-0 flex-1 text-[15px]"
        />
        <button
          type="button"
          disabled={disabled || pulling || anotherDownloadRunning || !tag.trim()}
          onClick={() => void models.start("chat", tag.trim())}
          className="btn btn--secondary btn--sm"
        >
          {pulling ? "Pulling…" : "Pull"}
        </button>
      </div>

      {anotherDownloadRunning && (
        <p className="text-sm text-text-secondary">Another model download is already in progress.</p>
      )}

      <div className="flex flex-wrap gap-2">
        {CHAT_MODEL_SUGGESTIONS.map((s) => (
          <button
            key={s}
            type="button"
            disabled={disabled}
            onClick={() => setTag(s)}
            className="btn btn--outline btn--sm max-w-full break-all text-left"
          >
            {s}
          </button>
        ))}
      </div>

      {pulling && (
        <div className="flex flex-col gap-1.5">
          <ProgressBar progress={models.progress} label={`Pulling ${tag}`} />
          <span role="status" aria-live="polite" className="mono-label break-words">
            {models.statusText ?? (models.status === "queued" ? "queued…" : "pulling…")}
          </span>
        </div>
      )}

      {isActiveJob && models.status === "error" && (
        <p role="alert" className="text-sm text-danger">
          {models.error}
        </p>
      )}

      {justPulled && (
        <div role="status" aria-live="polite" className="flex flex-wrap items-center gap-2">
          <p className="text-sm text-text-secondary">Download complete.</p>
          {chatModel !== tag && (
            <button
              type="button"
              disabled={disabled}
              onClick={() => setChatModel(tag)}
              className="btn btn--outline btn--sm"
            >
              Use as default
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export function SettingsClient({
  initialName,
  initialTagline,
  initialSystemPrompt,
  initialHfToken,
  initialChatModel,
  initialChatModelInstalled,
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
  initialChatModelInstalled: boolean;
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
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [persisted, setPersisted] = useState({
    name: initialName,
    tagline: initialTagline,
    systemPrompt: initialSystemPrompt,
    hfToken: initialHfToken,
    chatModel: initialChatModel,
  });

  const isDirty = useMemo(
    () =>
      name !== persisted.name ||
      tagline !== persisted.tagline ||
      systemPrompt !== persisted.systemPrompt ||
      hfToken !== persisted.hfToken ||
      chatModel !== persisted.chatModel,
    [chatModel, hfToken, name, persisted, systemPrompt, tagline],
  );

  const searchParams = useSearchParams();
  const download = searchParams.get("download");
  const [downloadKind, downloadKey] = (download?.split(":") ?? [null, null]) as [ModelKind | null, string | null];

  const cardRefs = useRef(new Map<string, HTMLDivElement>());
  const [advancedOpen, setAdvancedOpen] = useState(Boolean(initialSystemPrompt.trim() || initialHfToken.trim()));
  const [imageModelsOpen, setImageModelsOpen] = useState(downloadKind === "image");
  const [videoModelsOpen, setVideoModelsOpen] = useState(downloadKind === "video");

  useEffect(() => {
    if (!downloadKind || !downloadKey) return;
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    cardRefs.current
      .get(`${downloadKind}:${downloadKey}`)
      ?.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "center" });
  }, [downloadKind, downloadKey]);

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
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "save failed");
      setName(data.name);
      setTagline(data.tagline);
      setSystemPrompt(data.system_prompt);
      setHfToken(data.hf_token);
      setChatModel(data.chat_model);
      setPersisted({
        name: data.name,
        tagline: data.tagline,
        systemPrompt: data.system_prompt,
        hfToken: data.hf_token,
        chatModel: data.chat_model,
      });
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "save failed");
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="app-page app-route--settings settings-workspace w-full shrink-0 px-4 py-5 sm:px-6 sm:py-6">
      <aside className="settings-sidebar" aria-label="Settings navigation">
        <div>
          <p className="settings-kicker">Jinx / Configuration</p>
          <h1 className="settings-title">Settings</h1>
          <p className="settings-intro">Tune the local workspace without changing how your models or data are stored.</p>
        </div>

        <nav aria-label="Settings sections" className="app-settings-nav">
          <a href="#assistant"><span>01</span>Assistant</a>
          <a href="#models"><span>02</span>Models</a>
          <a href="#devices"><span>03</span>Devices</a>
        </nav>

        <div className="settings-sidebar__status">
          <span className="status-dot" data-tone={settingsAvailable ? "success" : "danger"} />
          <span>{settingsAvailable ? "Configuration available" : "Configuration offline"}</span>
        </div>
      </aside>

      <div className="settings-content min-w-0">
        <PageHeader className="settings-page-header">
          <div className="max-w-2xl">
            <p className="settings-kicker">Local workspace</p>
            <h2 className="page-title">Control center</h2>
            <p className="mt-1 max-w-xl text-sm text-text-secondary">
              Assistant behavior, installed models, and trusted devices in one place.
            </p>
          </div>
          <Badge>On this machine</Badge>
        </PageHeader>

        <p className="sr-only" role="status" aria-live="polite">{saved ? "All changes saved." : pending ? "Saving changes." : ""}</p>

        <form
          name="assistant-settings"
          className="min-w-0 flex flex-col"
          onSubmit={(event) => {
            event.preventDefault();
            setSaved(false);
            void save();
          }}
        >
          <section id="assistant" className="settings-section scroll-mt-16">
            <div className="settings-section__header">
              <p className="settings-section__index">01</p>
              <h2 className="section-title mt-2">Assistant</h2>
              <p className="mt-1 max-w-2xl text-sm text-text-secondary">
                Set the name shown in chat. Behavior instructions are optional.
              </p>
            </div>

            {!settingsAvailable && (
              <InlineNotice tone="danger" className="mx-4 mt-4 sm:mx-5">
                Couldn&rsquo;t load saved settings. Check that the local API is running, then refresh this page. Editing is
                disabled so blank fallback values cannot overwrite your configuration.
              </InlineNotice>
            )}

            <fieldset disabled={!settingsAvailable} className="settings-section__body flex flex-col disabled:opacity-60">
              <div className="settings-row-grid">
                <div className="settings-field-block">
                  <label htmlFor="assistant-name" className="field-label">
                    Assistant name
                  </label>
                  <p id="assistant-name-help" className="field-description">
                    Used where the system prompt references <code>{"{{name}}"}</code>.
                  </p>
                  <input
                    id="assistant-name"
                    name="assistant_name"
                    type="text"
                    value={name}
                    required
                    aria-describedby="assistant-name-help"
                    onChange={(event) => {
                      setName(event.target.value);
                      setSaved(false);
                    }}
                    autoComplete="off"
                    className="field-control text-[15px]"
                  />
                </div>

                <div className="settings-field-block">
                  <label htmlFor="assistant-tagline" className="field-label">
                    Character tagline
                  </label>
                  <p id="assistant-tagline-help" className="field-description">
                    The short line that introduces this assistant in chat.
                  </p>
                  <input
                    id="assistant-tagline"
                    name="assistant_tagline"
                    type="text"
                    value={tagline}
                    maxLength={120}
                    aria-describedby="assistant-tagline-help"
                    onChange={(event) => {
                      setTagline(event.target.value);
                      setSaved(false);
                    }}
                    autoComplete="off"
                    className="field-control text-[15px]"
                  />
                </div>
              </div>

              <details
                open={advancedOpen}
                onToggle={(event) => setAdvancedOpen(event.currentTarget.open)}
                className="disclosure settings-disclosure"
              >
                <summary className="flex flex-wrap font-display text-sm font-semibold">
                  <span>
                    Advanced behavior <span className="font-normal text-text-secondary">(optional)</span>
                  </span>
                  <Badge>{systemPrompt.trim() || hfToken.trim() ? "Configured" : "Optional"}</Badge>
                </summary>

                <div className="mt-5 flex flex-col gap-5">
                  <div>
                    <label htmlFor="system-prompt" className="field-label">
                      System prompt
                    </label>
                    <p id="system-prompt-help" className="field-description">
                      Add behavior instructions, or leave this blank for the model&rsquo;s natural behavior.
                    </p>
                    <textarea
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
                      className="field-control font-mono text-sm"
                    />
                  </div>

                  <div>
                    <label htmlFor="hf-token" className="field-label">
                      Hugging Face token
                    </label>
                    <p id="hf-token-help" className="field-description">
                      Only needed for gated downloads such as Flux. Get one at{" "}
                      <a
                        href="https://huggingface.co/settings/tokens"
                        target="_blank"
                        rel="noreferrer"
                        className="font-medium text-accent hover:underline"
                      >
                        huggingface.co/settings/tokens
                      </a>
                      . Save it before starting a gated download.
                    </p>
                    <input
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
                      className="field-control text-[15px]"
                    />
                  </div>
                </div>
              </details>
            </fieldset>
          </section>

          <section id="models" className="settings-section scroll-mt-16">
            <div className="settings-section__header">
              <p className="settings-section__index">02</p>
              <h2 className="section-title mt-2">Models</h2>
              <p className="mt-1 max-w-2xl text-sm text-text-secondary">
                Choose a default chat model. Image and video models can be added when you need them.
              </p>
            </div>

            <div className="settings-section__body flex flex-col">
              <div className="settings-model-default border-b border-border-subtle pb-6">
                <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h3 id="chat-model-heading" className="font-display text-[15px] font-semibold">
                      Default model
                    </h3>
                    <p className="mt-1 text-sm text-text-secondary">Used for new conversations.</p>
                  </div>
                  <Badge tone={initialChatModelInstalled ? "success" : persisted.chatModel ? "warning" : "neutral"}>
                    {initialChatModelInstalled ? "Ready" : persisted.chatModel ? "Download needed" : "Not set"}
                  </Badge>
                </div>
                <ChatModelSection
                  chatModel={chatModel}
                  savedChatModel={persisted.chatModel}
                  setChatModel={(value) => {
                    setChatModel(value);
                    setSaved(false);
                  }}
                  initialInstalled={initialChatModelInstalled}
                  disabled={!settingsAvailable}
                />
              </div>

              <details
                open={imageModelsOpen}
                onToggle={(event) => setImageModelsOpen(event.currentTarget.open)}
                className="disclosure settings-disclosure"
              >
                <summary className="flex cursor-pointer list-none flex-wrap items-center justify-between gap-3">
                  <span>
                    <span className="block font-display text-[15px] font-semibold">Image models</span>
                    <span className="mt-1 block text-sm text-text-secondary">Optional models for image generation.</span>
                  </span>
                  <Badge>{installedModelLabel(imageModels, imageModelsAvailable)}</Badge>
                </summary>
                <div className="border-t border-border-subtle pt-2">
                  {!imageModelsAvailable ? (
                    <InlineNotice tone="danger" className="my-3">Image models are unavailable. Check the local API, then refresh.</InlineNotice>
                  ) : (
                    <div className="divide-y divide-border-subtle">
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
                      {imageModels.length === 0 && <p className="py-3 text-sm text-text-secondary">No image models configured.</p>}
                    </div>
                  )}
                </div>
              </details>

              <details
                open={videoModelsOpen}
                onToggle={(event) => setVideoModelsOpen(event.currentTarget.open)}
                className="disclosure settings-disclosure"
              >
                <summary className="flex cursor-pointer list-none flex-wrap items-center justify-between gap-3">
                  <span>
                    <span className="block font-display text-[15px] font-semibold">Video models</span>
                    <span className="mt-1 block text-sm text-text-secondary">Optional models for video generation.</span>
                  </span>
                  <Badge>{installedModelLabel(videoModels, videoModelsAvailable)}</Badge>
                </summary>
                <div className="border-t border-border-subtle pt-2">
                  {!videoModelsAvailable ? (
                    <InlineNotice tone="danger" className="my-3">Video models are unavailable. Check the local API, then refresh.</InlineNotice>
                  ) : (
                    <div className="divide-y divide-border-subtle">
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
                      {videoModels.length === 0 && <p className="py-3 text-sm text-text-secondary">No video models configured.</p>}
                    </div>
                  )}
                </div>
              </details>
            </div>
          </section>

          {(isDirty || pending || error) && (
            <div className="app-settings-savebar sticky bottom-4 z-20 flex flex-col gap-3 rounded-md border border-border-strong p-3 sm:flex-row sm:items-center sm:justify-between">
              <div aria-live="polite" className="min-w-0 text-sm text-text-secondary">
                {error ? (
                  <p role="alert" className="text-danger">
                    {error}
                  </p>
                ) : pending ? (
                  <p role="status">Saving changes…</p>
                ) : (
                  <p role="status">You have unsaved changes.</p>
                )}
              </div>
              <button type="submit" disabled={pending || !settingsAvailable || !isDirty} className="btn shrink-0">
                {pending ? "Saving…" : "Save changes"}
              </button>
            </div>
          )}
        </form>

        <PairedDevicesSection />
      </div>
    </div>
  );
}
