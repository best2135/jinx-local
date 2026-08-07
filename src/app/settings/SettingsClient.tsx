"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import QRCode from "qrcode";

import { ConfirmDialog } from "@/components/ConfirmDialog";
import { useGeneration } from "@/components/GenerationProvider";
import { ProgressBar } from "@/components/ProgressBar";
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
      <section id="devices" className="app-panel card scroll-mt-6 overflow-hidden">
        <div className="flex items-center justify-between border-b border-rule px-5 py-4">
          <h2 className="font-display text-lg font-semibold tracking-[-0.015em]">Paired devices</h2>
        </div>

        <div className="flex flex-col gap-5 p-5">
          <p className="text-sm leading-relaxed text-ink-2">
            pair the jinx mobile app to this PC by scanning a QR code. the phone never runs any model itself, it just
            talks to this machine.
          </p>

          {!pairing && (
            <button
              type="button"
              onClick={() => void startPairing()}
              disabled={pairingPending}
              className="btn btn--outline self-start"
            >
              {pairingPending ? "creating code…" : "show pairing code"}
            </button>
          )}

          {pairing && (
            <div
              role="status"
              aria-live="polite"
              className="flex max-w-full flex-col items-center gap-3 self-start rounded-lg border border-rule p-4"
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
              <p className="text-center text-[13px] text-ink-2">
                expires{" "}
                <time dateTime={pairing.expiresAt}>{new Date(pairing.expiresAt).toLocaleTimeString()}</time>, waiting
                for scan…
              </p>
              <button type="button" onClick={() => setPairing(null)} className="btn btn--outline btn--sm">
                cancel pairing
              </button>
            </div>
          )}

          {error && (
            <p role="alert" className="text-sm text-accent-ink">
              {error}
            </p>
          )}

          <div className="flex flex-col border-t border-rule">
            {devices === null && (
              <p role="status" className="py-3 text-sm text-ink-2">
                loading devices…
              </p>
            )}
            {devices && devices.length === 0 && !error && (
              <p className="py-3 text-sm text-ink-2">no devices paired yet.</p>
            )}
            {activeDevices.map((device) => (
              <div key={device.id} className="flex items-center justify-between gap-3 border-b border-rule py-3">
                <div className="min-w-0 flex-1">
                  <span className="block break-words text-sm font-medium">{device.name}</span>
                  <span className="block text-[13px] text-ink-2">
                    last seen{" "}
                    <time dateTime={device.last_seen_at}>{new Date(device.last_seen_at).toLocaleString()}</time>
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => setRevokeTarget(device)}
                  disabled={revokingId === device.id}
                  className="btn btn--outline btn--sm shrink-0"
                >
                  {revokingId === device.id ? "revoking…" : "revoke"}
                </button>
              </div>
            ))}

            {devices && activeDevices.length === 0 && devices.length > 0 && (
              <p className="py-3 text-sm text-ink-2">no active devices.</p>
            )}

            {revokedDevices.length > 0 && (
              <details className="pt-3">
                <summary className="cursor-pointer text-sm font-medium text-ink-2 hover:text-ink">
                  revoked devices ({revokedDevices.length})
                </summary>
                <div className="mt-2 divide-y divide-rule border-t border-rule">
                  {revokedDevices.map((device) => (
                    <div key={device.id} className="min-w-0 py-3">
                      <span className="block break-words text-sm font-medium">{device.name}</span>
                      <span className="block text-[13px] text-ink-2">
                        last seen{" "}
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

function licenseLabel(license: ModelInfo["license"]) {
  if (license === "gated-hf") return "Hugging Face token required";
  if (license === "gated-civitai") return "manual install only";
  return "open license";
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
        "flex scroll-mt-24 flex-col gap-2 px-1 py-4 text-sm first:pt-0 last:pb-0 " +
        (highlighted ? "rounded-lg bg-paper-2 ring-2 ring-accent-ink ring-offset-2 ring-offset-paper" : "")
      }
    >
      <div className="flex items-start justify-between gap-3">
        <div className="flex flex-col">
          <span className="font-medium">{model.label}</span>
          {model.hint && <span className="text-[13px] text-ink-2">{model.hint}</span>}
        </div>
        <span className="mono-label shrink-0 rounded-full bg-paper-2 px-2.5 py-1">
          {installed ? "installed" : "not installed"}
        </span>
      </div>

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-ink-2">
        {model.size_gb != null && <span>~{model.size_gb} GB</span>}
        <span>{licenseLabel(model.license)}</span>
        {model.source_url && (
          <a
            href={model.source_url}
            target="_blank"
            rel="noreferrer"
            className="font-medium text-accent-ink hover:underline"
          >
            source
          </a>
        )}
      </div>

      {model.license_note && <p className="text-[13px] text-ink-2">{model.license_note}</p>}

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
              className="btn btn--sm self-start"
            >
              download
            </button>
          )}
          {!canAutoDownload && model.license === "gated-hf" && (
            <p className="text-[13px] text-ink-2">add a Hugging Face token above to enable this download.</p>
          )}
          {anotherDownloadRunning && (
            <p className="text-[13px] text-ink-2">another model download is already in progress.</p>
          )}
          {isActiveJob && models.status === "error" && (
            <p role="alert" className="text-[13px] text-accent-ink">
              {models.error}
            </p>
          )}
        </div>
      )}

      {!installed && !model.downloadable && (
        <p className="text-[13px] text-ink-2">no automatic download for this one. see the notes above.</p>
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
      <p className="min-w-0 break-words text-sm text-ink-2">
        saved default for new chats and legacy unpinned sessions:{" "}
        <span className="font-mono text-ink">{savedChatModel || "none set"}</span>{" "}
        <span className="mono-label rounded-full bg-paper-2 px-2 py-0.5">
          {savedModelInstalled ? "installed" : "not installed"}
        </span>
      </p>

      {chatModel !== savedChatModel && (
        <p role="status" className="break-words text-sm text-ink-2">
          default after save: <span className="font-mono text-ink">{chatModel}</span>
        </p>
      )}

      <label htmlFor="chat-model-tag" className="font-display text-sm font-semibold">
        model tag to pull
      </label>
      <div className="flex flex-wrap items-center gap-2">
        <input
          id="chat-model-tag"
          name="chat_model_tag"
          type="text"
          value={tag}
          onChange={(e) => setTag(e.target.value)}
          placeholder="e.g. llama3.1:8b"
          autoComplete="off"
          spellCheck={false}
          disabled={disabled}
          className="field-control min-w-0 flex-1 text-[15px]"
        />
        <button
          type="button"
          disabled={disabled || pulling || anotherDownloadRunning || !tag.trim()}
          onClick={() => void models.start("chat", tag.trim())}
          className="btn btn--sm"
        >
          {pulling ? "pulling…" : "pull"}
        </button>
      </div>

      {anotherDownloadRunning && (
        <p className="text-sm text-ink-2">another model download is already in progress.</p>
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
        <p role="alert" className="text-sm text-accent-ink">
          {models.error}
        </p>
      )}

      {justPulled && (
        <div role="status" aria-live="polite" className="flex flex-wrap items-center gap-2">
          <p className="text-sm text-ink-2">download complete.</p>
          {chatModel !== tag && (
            <button
              type="button"
              disabled={disabled}
              onClick={() => setChatModel(tag)}
              className="btn btn--outline btn--sm"
            >
              use as default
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
    <div className="app-page app-route--settings mx-auto flex w-full max-w-[1040px] flex-col gap-6 px-4 py-7 sm:px-7 sm:py-8">
      <header className="app-route-heading flex flex-wrap items-end justify-between gap-4 border-b border-rule pb-5">
        <div>
          <p className="eyebrow">Workspace</p>
          <h1 className="mt-2 font-display text-3xl font-semibold tracking-[-0.055em] sm:text-4xl">Settings</h1>
        </div>
        <p className="max-w-xs text-right text-sm leading-relaxed text-ink-2">Manage the assistant, installed models, and devices that can reach this machine.</p>
      </header>
      <nav aria-label="Settings sections" className="app-settings-nav flex flex-wrap gap-x-5 gap-y-2 border-b border-rule pb-3">
        <a href="#assistant" className="text-sm font-medium text-ink-2 hover:text-ink">
          Assistant
        </a>
        <a href="#models" className="text-sm font-medium text-ink-2 hover:text-ink">
          Models
        </a>
        <a href="#devices" className="text-sm font-medium text-ink-2 hover:text-ink">
          Paired devices
        </a>
      </nav>

      <form
        name="assistant-settings"
        className="flex flex-col gap-6"
        onSubmit={(event) => {
          event.preventDefault();
          setSaved(false);
          void save();
        }}
      >
        <section id="assistant" className="app-panel card scroll-mt-6 overflow-hidden">
          <div className="flex items-center justify-between border-b border-rule px-5 py-4">
            <h2 className="font-display text-lg font-semibold tracking-[-0.015em]">Assistant</h2>
          </div>

          {!settingsAvailable && (
            <p role="alert" className="border-b border-rule px-5 py-3 text-sm text-accent-ink">
              couldn&rsquo;t load saved settings. check that the local API is running, then refresh this page. editing is
              disabled so blank fallback values cannot overwrite your configuration.
            </p>
          )}

          <fieldset disabled={!settingsAvailable} className="flex flex-col gap-5 p-5 disabled:opacity-60">
            <div>
              <label htmlFor="assistant-name" className="mb-2 block font-display text-sm font-semibold">
                Assistant name
              </label>
              <p id="assistant-name-help" className="mb-2 text-sm text-ink-2">
                used anywhere the system prompt below references <code>{"{{name}}"}</code>.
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

            <div>
              <label htmlFor="assistant-tagline" className="mb-2 block font-display text-sm font-semibold">
                Character tagline
              </label>
              <p id="assistant-tagline-help" className="mb-2 text-sm text-ink-2">
                the short line that introduces this assistant in the chat workspace.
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

            <div>
              <label htmlFor="system-prompt" className="mb-2 block font-display text-sm font-semibold">
                System prompt <span className="font-normal text-ink-2">(optional)</span>
              </label>
              <p id="system-prompt-help" className="mb-2 text-sm text-ink-2">
                leave this blank for a neutral model with no additional behavior instructions.
              </p>
              <textarea
                id="system-prompt"
                name="system_prompt"
                value={systemPrompt}
                onChange={(event) => {
                  setSystemPrompt(event.target.value);
                  setSaved(false);
                }}
                rows={14}
                autoComplete="off"
                spellCheck={false}
                aria-describedby="system-prompt-help"
                className="field-control font-mono text-sm"
              />
            </div>

            <div>
              <label htmlFor="hf-token" className="mb-2 block font-display text-sm font-semibold">
                Hugging Face token
              </label>
              <p id="hf-token-help" className="mb-2 text-sm text-ink-2">
                only needed for gated downloads below (Flux.1 Dev). Get one at{" "}
                <a
                  href="https://huggingface.co/settings/tokens"
                  target="_blank"
                  rel="noreferrer"
                  className="font-medium text-accent-ink hover:underline"
                >
                  huggingface.co/settings/tokens
                </a>
                . save the token before starting a gated download.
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
          </fieldset>
        </section>

        <section id="models" className="app-panel card scroll-mt-6 overflow-hidden">
          <div className="flex items-center justify-between border-b border-rule px-5 py-4">
            <h2 className="font-display text-lg font-semibold tracking-[-0.015em]">Models</h2>
          </div>

          <div className="flex flex-col gap-7 p-5">
            <section aria-labelledby="image-models-heading">
              <h3 id="image-models-heading" className="mb-3 font-display text-sm font-semibold">
                Image generation
              </h3>
              {!imageModelsAvailable ? (
                <p role="alert" className="text-sm text-accent-ink">
                  image models are unavailable. check the local API, then refresh.
                </p>
              ) : (
                <div className="divide-y divide-rule">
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
                  {imageModels.length === 0 && <p className="py-3 text-sm text-ink-2">no image models configured.</p>}
                </div>
              )}
            </section>

            <section aria-labelledby="video-models-heading" className="border-t border-rule pt-7">
              <h3 id="video-models-heading" className="mb-3 font-display text-sm font-semibold">
                Video generation
              </h3>
              {!videoModelsAvailable ? (
                <p role="alert" className="text-sm text-accent-ink">
                  video models are unavailable. check the local API, then refresh.
                </p>
              ) : (
                <div className="divide-y divide-rule">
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
                  {videoModels.length === 0 && <p className="py-3 text-sm text-ink-2">no video models configured.</p>}
                </div>
              )}
            </section>

            <section aria-labelledby="chat-model-heading" className="border-t border-rule pt-7">
              <h3 id="chat-model-heading" className="mb-3 font-display text-sm font-semibold">
                Chat default
              </h3>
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
            </section>
          </div>
        </section>

        <div className="app-settings-savebar sticky bottom-4 z-20 flex flex-col gap-3 rounded-[var(--radius-card)] border border-rule bg-paper p-3 sm:flex-row sm:items-center sm:justify-between">
          <div aria-live="polite" className="min-w-0 text-sm text-ink-2">
            {error ? (
              <p role="alert" className="text-accent-ink">
                {error}
              </p>
            ) : saved ? (
              <p role="status">settings saved.</p>
            ) : isDirty ? (
              <p role="status">unsaved changes.</p>
            ) : (
              <p role="status">settings match the saved configuration.</p>
            )}
          </div>
          <button type="submit" disabled={pending || !settingsAvailable || !isDirty} className="btn shrink-0">
            {pending ? "saving…" : "save settings"}
          </button>
        </div>
      </form>

      <PairedDevicesSection />
    </div>
  );
}
