"use client";

import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import QRCode from "qrcode";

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

  async function refreshDevices(): Promise<DeviceInfo[] | null> {
    try {
      const res = await fetch("/api/devices");
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "couldn't load devices");
      setDevices(data.devices);
      return data.devices as DeviceInfo[];
    } catch (err) {
      setError(err instanceof Error ? err.message : "couldn't load devices");
      return null;
    }
  }

  useEffect(() => {
    (async () => {
      try {
        const res = await fetch("/api/devices");
        const data = await res.json();
        if (!res.ok) throw new Error(data.error ?? "couldn't load devices");
        setDevices(data.devices);
      } catch (err) {
        setError(err instanceof Error ? err.message : "couldn't load devices");
      }
    })();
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

  async function startPairing() {
    setError(null);
    try {
      const res = await fetch("/api/pairing/start", { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "couldn't start pairing");
      const payload = JSON.stringify({ host: window.location.origin, code: data.code });
      const qrDataUrl = await QRCode.toDataURL(payload, { margin: 1, width: 220 });
      setPairing({ code: data.code, expiresAt: data.expires_at, qrDataUrl });
    } catch (err) {
      setError(err instanceof Error ? err.message : "couldn't start pairing");
    }
  }

  async function revoke(id: string) {
    setError(null);
    try {
      const res = await fetch(`/api/devices/${id}`, { method: "DELETE" });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.error ?? "couldn't revoke device");
      }
      await refreshDevices();
    } catch (err) {
      setError(err instanceof Error ? err.message : "couldn't revoke device");
    }
  }

  return (
    <div className="card overflow-hidden">
      <div className="flex items-center justify-between border-b border-rule px-5 py-3.5">
        <h2 className="font-display text-base font-semibold">paired devices</h2>
      </div>

      <div className="flex flex-col gap-5 p-5">
        <p className="text-sm text-ink-2">
          pair the jinx mobile app to this PC by scanning a QR code. the phone never runs any model itself, it just
          talks to this machine.
        </p>

        {!pairing && (
          <button type="button" onClick={() => void startPairing()} className="btn btn--outline self-start">
            show pairing code
          </button>
        )}

        {pairing && (
          <div className="flex flex-col items-center gap-3 self-start rounded-lg border border-rule p-4">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={pairing.qrDataUrl} alt="pairing QR code" width={220} height={220} />
            <p className="mono-label">{pairing.code}</p>
            <p className="text-[13px] text-ink-2">
              expires {new Date(pairing.expiresAt).toLocaleTimeString()}, waiting for scan…
            </p>
          </div>
        )}

        {error && (
          <p role="alert" className="text-sm text-accent-ink">
            {error}
          </p>
        )}

        <div className="flex flex-col divide-y divide-rule border-t border-rule">
          {devices === null && <p className="py-3 text-sm text-ink-2">loading…</p>}
          {devices && devices.length === 0 && <p className="py-3 text-sm text-ink-2">no devices paired yet.</p>}
          {devices?.map((d) => (
            <div key={d.id} className="flex items-center justify-between gap-3 py-3">
              <div className="flex flex-col">
                <span className="text-sm font-medium">
                  {d.name} {d.revoked && <span className="mono-label ml-1">revoked</span>}
                </span>
                <span className="text-[13px] text-ink-2">last seen {new Date(d.last_seen_at).toLocaleString()}</span>
              </div>
              {!d.revoked && (
                <button type="button" onClick={() => void revoke(d.id)} className="btn btn--outline btn--sm">
                  revoke
                </button>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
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
  const installed = model.installed || (isActiveJob && models.status === "done");
  const canAutoDownload = model.downloadable && (model.license !== "gated-hf" || hfTokenSaved);

  return (
    <div
      ref={registerRef}
      className={
        "flex flex-col gap-2 rounded-lg border px-3.5 py-3 text-sm transition-colors " +
        (highlighted ? "border-accent-ink ring-2 ring-accent-ink ring-offset-2 ring-offset-paper" : "border-rule")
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
        {model.size_gb != null && <span>~{model.size_gb}GB</span>}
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
              <ProgressBar progress={models.progress} />
              <span className="mono-label">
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
              disabled={!canAutoDownload}
              onClick={() => void models.start(kind, model.key)}
              className="btn btn--sm self-start"
            >
              download
            </button>
          )}
          {!canAutoDownload && model.license === "gated-hf" && (
            <p className="text-[13px] text-ink-2">add a Hugging Face token above to enable this download.</p>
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
  setChatModel,
  initialInstalled,
}: {
  chatModel: string;
  setChatModel: (v: string) => void;
  initialInstalled: boolean;
}) {
  const { models } = useGeneration();
  const [tag, setTag] = useState(chatModel);
  const isActiveJob = models.kind === "chat" && models.key === tag;
  const pulling = isActiveJob && (models.status === "queued" || models.status === "running");
  const justPulled = isActiveJob && models.status === "done";

  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm text-ink-2">
        currently active: <span className="font-mono">{chatModel || "none set"}</span>{" "}
        <span className="mono-label rounded-full bg-paper-2 px-2 py-0.5">
          {initialInstalled || justPulled ? "installed" : "not installed"}
        </span>
      </p>

      <div className="flex flex-wrap items-center gap-2">
        <input
          type="text"
          value={tag}
          onChange={(e) => setTag(e.target.value)}
          placeholder="e.g. llama3.1:8b"
          autoComplete="off"
          className="min-w-0 flex-1 rounded-lg border border-rule bg-paper px-3.5 py-2.5 text-[15px] outline-none focus-visible:border-accent-ink"
        />
        <button
          type="button"
          disabled={pulling || !tag.trim()}
          onClick={() => void models.start("chat", tag.trim())}
          className="btn btn--sm"
        >
          {pulling ? "pulling…" : "pull"}
        </button>
      </div>

      <div className="flex flex-wrap gap-2">
        {CHAT_MODEL_SUGGESTIONS.map((s) => (
          <button key={s} type="button" onClick={() => setTag(s)} className="btn btn--outline btn--sm">
            {s}
          </button>
        ))}
      </div>

      {pulling && (
        <div className="flex flex-col gap-1.5">
          <ProgressBar progress={models.progress} />
          <span className="mono-label">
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
        <div className="flex items-center gap-2">
          <p className="text-sm text-ink-2">pulled.</p>
          {chatModel !== tag && (
            <button type="button" onClick={() => setChatModel(tag)} className="btn btn--outline btn--sm">
              use this model
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export function SettingsClient({
  initialName,
  initialSystemPrompt,
  initialHfToken,
  initialChatModel,
  initialChatModelInstalled,
  imageModels,
  videoModels,
}: {
  initialName: string;
  initialSystemPrompt: string;
  initialHfToken: string;
  initialChatModel: string;
  initialChatModelInstalled: boolean;
  imageModels: ModelInfo[];
  videoModels: ModelInfo[];
}) {
  const [name, setName] = useState(initialName);
  const [systemPrompt, setSystemPrompt] = useState(initialSystemPrompt);
  const [hfToken, setHfToken] = useState(initialHfToken);
  const [chatModel, setChatModel] = useState(initialChatModel);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const searchParams = useSearchParams();
  const download = searchParams.get("download");
  const [downloadKind, downloadKey] = (download?.split(":") ?? [null, null]) as [ModelKind | null, string | null];

  const cardRefs = useRef(new Map<string, HTMLDivElement>());

  useEffect(() => {
    if (!downloadKind || !downloadKey) return;
    cardRefs.current.get(`${downloadKind}:${downloadKey}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [downloadKind, downloadKey]);

  async function save() {
    setPending(true);
    setError(null);
    setSaved(false);
    try {
      const res = await fetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, system_prompt: systemPrompt, hf_token: hfToken, chat_model: chatModel }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "save failed");
      setName(data.name);
      setSystemPrompt(data.system_prompt);
      setHfToken(data.hf_token);
      setChatModel(data.chat_model);
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "save failed");
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-6 px-6 py-8">
      <div className="card overflow-hidden">
        <div className="flex items-center justify-between border-b border-rule px-5 py-3.5">
          <h1 className="font-display text-base font-semibold">settings</h1>
        </div>

        <form
          className="flex flex-col gap-5 p-5"
          onSubmit={(e) => {
            e.preventDefault();
            setSaved(false);
            void save();
          }}
        >
          <div>
            <label htmlFor="assistant-name" className="mb-2 block font-display text-sm font-semibold">
              assistant name
            </label>
            <p className="mb-2 text-sm text-ink-2">
              used anywhere the system prompt below references <code>{"{{name}}"}</code>.
            </p>
            <input
              id="assistant-name"
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              autoComplete="off"
              className="w-full rounded-lg border border-rule bg-paper px-3.5 py-2.5 text-[15px] outline-none focus-visible:border-accent-ink"
            />
          </div>

          <div>
            <label htmlFor="system-prompt" className="mb-2 block font-display text-sm font-semibold">
              system prompt
            </label>
            <textarea
              id="system-prompt"
              value={systemPrompt}
              onChange={(e) => setSystemPrompt(e.target.value)}
              rows={16}
              autoComplete="off"
              spellCheck={false}
              className="w-full resize-y rounded-lg border border-rule bg-paper px-3.5 py-2.5 font-mono text-sm outline-none focus-visible:border-accent-ink"
            />
          </div>

          <div>
            <label htmlFor="hf-token" className="mb-2 block font-display text-sm font-semibold">
              hugging face token
            </label>
            <p className="mb-2 text-sm text-ink-2">
              only needed for gated downloads below (Flux.1 Dev). Get one at{" "}
              <a
                href="https://huggingface.co/settings/tokens"
                target="_blank"
                rel="noreferrer"
                className="font-medium text-accent-ink hover:underline"
              >
                huggingface.co/settings/tokens
              </a>
              .
            </p>
            <input
              id="hf-token"
              type="password"
              value={hfToken}
              onChange={(e) => setHfToken(e.target.value)}
              autoComplete="off"
              placeholder="hf_…"
              className="w-full rounded-lg border border-rule bg-paper px-3.5 py-2.5 text-[15px] outline-none focus-visible:border-accent-ink"
            />
          </div>

          {error && (
            <p role="alert" className="text-sm text-accent-ink">
              {error}
            </p>
          )}
          {saved && !error && <p className="text-sm text-ink-2">saved.</p>}

          <div className="flex items-center gap-3">
            <button type="submit" disabled={pending} className="btn">
              {pending ? "saving…" : "save"}
            </button>
          </div>
        </form>
      </div>

      <div className="card overflow-hidden">
        <div className="flex items-center justify-between border-b border-rule px-5 py-3.5">
          <h2 className="font-display text-base font-semibold">models</h2>
        </div>

        <div className="flex flex-col gap-6 p-5">
          <div>
            <h3 className="mb-3 font-display text-sm font-semibold">image generation</h3>
            <div className="flex flex-col gap-3">
              {imageModels.map((m) => (
                <ModelCard
                  key={m.key}
                  model={m}
                  kind="image"
                  hfTokenSaved={!!hfToken.trim()}
                  highlighted={downloadKind === "image" && downloadKey === m.key}
                  registerRef={(el) => {
                    if (el) cardRefs.current.set(`image:${m.key}`, el);
                    else cardRefs.current.delete(`image:${m.key}`);
                  }}
                />
              ))}
              {imageModels.length === 0 && <p className="text-sm text-ink-2">no image models configured.</p>}
            </div>
          </div>

          <div>
            <h3 className="mb-3 font-display text-sm font-semibold">video generation</h3>
            <div className="flex flex-col gap-3">
              {videoModels.map((m) => (
                <ModelCard
                  key={m.key}
                  model={m}
                  kind="video"
                  hfTokenSaved={!!hfToken.trim()}
                  highlighted={downloadKind === "video" && downloadKey === m.key}
                  registerRef={(el) => {
                    if (el) cardRefs.current.set(`video:${m.key}`, el);
                    else cardRefs.current.delete(`video:${m.key}`);
                  }}
                />
              ))}
              {videoModels.length === 0 && <p className="text-sm text-ink-2">no video models configured.</p>}
            </div>
          </div>

          <div>
            <h3 className="mb-3 font-display text-sm font-semibold">chat model</h3>
            <ChatModelSection
              chatModel={chatModel}
              setChatModel={setChatModel}
              initialInstalled={initialChatModelInstalled}
            />
          </div>
        </div>
      </div>

      <PairedDevicesSection />
    </div>
  );
}
