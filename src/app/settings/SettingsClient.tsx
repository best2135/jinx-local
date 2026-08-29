"use client";

import { Bot, Cpu, Database, Globe2, Info, KeyRound, Loader2, Palette, Plus, RefreshCw, Search, ShieldCheck, SlidersHorizontal, Smartphone, Trash2 } from "lucide-react";
import QRCode from "qrcode";
import { useEffect, useMemo, useState } from "react";

import { ConfirmDialog } from "@/components/ConfirmDialog";
import { useJinxClient } from "@/components/JinxClientProvider";
import { InstalledModelPicker } from "@/components/InstalledModelPicker";
import { ModelLibrary } from "@/components/settings/ModelLibrary";
import { CharacterSettings } from "./CharacterSettings";
import { LoraLibrarySettings } from "./LoraLibrarySettings";
import { SettingsPreferences } from "./SettingsPreferences";
import {
  normalizeSettingsSection,
  SETTINGS_SECTIONS,
  type CanonicalSettingsSection,
  type SettingsSection,
} from "./settings-sections";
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
import type {
  JinxCharacterInfo as CharacterInfo,
  JinxCredentialMetadata,
  JinxDeviceInfo as DeviceInfo,
  JinxImageLoraInfo as ImageLoraInfo,
  JinxMcpServerConfig as McpServerConfig,
  JinxModelInfo as ModelInfo,
  JinxModelKind as ModelKind,
} from "@/lib/jinx-client/types";

const DEVICE_POLL_MS = 3000;

const MCP_CREDENTIAL_ID = /^[A-Za-z0-9._-]{1,128}$/;

function DesktopMcpCredentialsSection({
  defaultCredentialId,
}: {
  defaultCredentialId?: string;
}) {
  const client = useJinxClient();
  const [metadata, setMetadata] = useState<JinxCredentialMetadata[]>([]);
  const [credentialId, setCredentialId] = useState(defaultCredentialId ?? "default");
  const [secret, setSecret] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void client.settings.credentials
      .listMetadata()
      .then((next) => {
        if (!cancelled) setMetadata(next);
      })
      .catch((cause) => {
        if (!cancelled) setError(cause instanceof Error ? cause.message : "couldn't read saved credentials");
      });
    return () => {
      cancelled = true;
    };
  }, [client]);

  const mcpCredentials = metadata.filter((item) => item.reference.kind === "mcp");

  async function saveCredential() {
    const id = credentialId.trim();
    if (!MCP_CREDENTIAL_ID.test(id)) {
      setError("Credential reference may use only letters, numbers, dots, underscores, and hyphens.");
      return;
    }
    if (!secret.trim()) {
      setError("Enter an MCP credential first.");
      return;
    }
    setPending(true);
    setError(null);
    setMessage(null);
    try {
      await client.settings.credentials.store({ kind: "mcp", id, secret });
      setSecret("");
      setMessage("MCP credential saved in Windows Credential Manager.");
      setMetadata(await client.settings.credentials.listMetadata());
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't save the MCP credential");
    } finally {
      setPending(false);
    }
  }

  async function removeCredential(id: string) {
    setPending(true);
    setError(null);
    setMessage(null);
    try {
      await client.settings.credentials.delete({ kind: "mcp", id });
      setMessage("MCP credential removed from Windows Credential Manager.");
      setMetadata(await client.settings.credentials.listMetadata());
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn't remove the MCP credential");
    } finally {
      setPending(false);
    }
  }

  return (
    <section aria-labelledby="mcp-credentials-heading" className="mt-8 flex flex-col gap-4">
      <div>
        <h3 id="mcp-credentials-heading" className="text-lg font-semibold tracking-[-0.02em]">MCP credentials</h3>
        <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
          Save credentials by opaque reference. Jinx never displays a saved value; enter the same reference in an MCP server row above when the managed runtime supports it.
        </p>
      </div>
      <div className="flex flex-col gap-4 rounded-xl border px-5 py-5">
        <div className="grid gap-3 sm:grid-cols-[minmax(10rem,0.7fr)_minmax(14rem,1.3fr)_auto] sm:items-end">
          <div className="space-y-2">
            <Label htmlFor="mcp-credential-id">Credential reference</Label>
            <Input
              id="mcp-credential-id"
              value={credentialId}
              onChange={(event) => {
                setCredentialId(event.target.value);
                setError(null);
                setMessage(null);
              }}
              placeholder="default"
              autoComplete="off"
              spellCheck={false}
              disabled={pending}
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="mcp-credential-secret">Secret</Label>
            <Input
              id="mcp-credential-secret"
              type="password"
              value={secret}
              onChange={(event) => {
                setSecret(event.target.value);
                setError(null);
                setMessage(null);
              }}
              autoComplete="new-password"
              spellCheck={false}
              placeholder="Enter a new credential"
              disabled={pending}
            />
          </div>
          <Button type="button" onClick={() => void saveCredential()} disabled={pending || !secret.trim()}>
            {pending ? <Loader2 className="animate-spin" aria-hidden="true" /> : <KeyRound aria-hidden="true" />}
            {pending ? "Saving…" : "Save credential"}
          </Button>
        </div>
        {mcpCredentials.length > 0 && (
          <div className="divide-y rounded-lg border" aria-label="Saved MCP credentials">
            {mcpCredentials.map((item) => (
              <div key={item.reference.id} className="flex flex-wrap items-center justify-between gap-3 px-3 py-3">
                <div className="min-w-0">
                  <span className="block text-sm font-medium">{item.reference.id}</span>
                  <span className="block text-xs text-muted-foreground">MCP credential saved; value hidden</span>
                </div>
                <Button type="button" variant="outline" size="sm" onClick={() => void removeCredential(item.reference.id)} disabled={pending}>
                  Remove
                </Button>
              </div>
            ))}
          </div>
        )}
        {message && <p role="status" className="text-sm text-muted-foreground">{message}</p>}
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      </div>
    </section>
  );
}

function PairedDevicesSection() {
  const client = useJinxClient();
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
      const data = await client.connections.list();
      setDevices(data.devices);
      return data.devices;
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
        const data = await client.connections.list();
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
  }, [client]);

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
      const data = await client.connections.startPairing(pairingNetwork);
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
      await client.connections.revoke(id);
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

export type { SettingsSection } from "./settings-sections";

const SETTINGS_ICONS: Record<CanonicalSettingsSection, typeof SlidersHorizontal> = {
  general: SlidersHorizontal,
  appearance: Palette,
  privacy: Globe2,
  data: Database,
  updates: RefreshCw,
  about: Info,
  models: Cpu,
  characters: Bot,
  devices: Smartphone,
  diagnostics: ShieldCheck,
};

export interface SettingsClientProps {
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
  /** Navigation is injected by the static desktop host; browser routes fall back to a full navigation. */
  onNavigate?: (path: string) => void;
  /** Optional section selected by a desktop navigation item. */
  initialSection?: SettingsSection;
  /** Render as a normal workspace surface inside the desktop shell. */
  embedded?: boolean;
}

function defaultSettingsNavigate(path: string) {
  if (typeof window !== "undefined") window.location.assign(path);
}

function readSettingsUrl() {
  if (typeof window === "undefined") return { downloadKind: null as ModelKind | null, downloadKey: null as string | null, section: null as string | null };
  const params = new URLSearchParams(window.location.search);
  const download = params.get("download");
  const [downloadKind, downloadKey] = (download?.split(":") ?? [null, null]) as [ModelKind | null, string | null];
  return { downloadKind, downloadKey, section: params.get("section") ?? (window.location.hash.slice(1) || null) };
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
  onNavigate = defaultSettingsNavigate,
  initialSection,
  embedded = false,
}: SettingsClientProps) {
  const client = useJinxClient();
  const settingsWritable = settingsAvailable && client.settings.capabilities.credentialStore !== "unavailable";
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

  const [urlState, setUrlState] = useState(readSettingsUrl);
  const [activeSection, setActiveSection] = useState<CanonicalSettingsSection>(
    normalizeSettingsSection(initialSection) ?? "general",
  );
  const { downloadKind, downloadKey } = urlState;

  const [settingsSearch, setSettingsSearch] = useState("");

  useEffect(() => {
    function syncSectionFromUrl() {
      const nextUrlState = readSettingsUrl();
      setUrlState(nextUrlState);
      const querySection = nextUrlState.section;
      const normalizedQuery = normalizeSettingsSection(querySection);
      const nextSection = nextUrlState.downloadKind
        ? "models"
        : normalizedQuery
          ? normalizedQuery
          : normalizeSettingsSection(initialSection) ?? "general";
      setActiveSection(nextSection);
    }

    syncSectionFromUrl();
    window.addEventListener("popstate", syncSectionFromUrl);
    window.addEventListener("hashchange", syncSectionFromUrl);
    return () => {
      window.removeEventListener("popstate", syncSectionFromUrl);
      window.removeEventListener("hashchange", syncSectionFromUrl);
    };
  }, [downloadKind, initialSection]);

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
    if (!settingsWritable) return;
    setPending(true);
    setError(null);
    setSaved(false);
    try {
      const data = await client.settings.update({
        name,
        tagline,
        systemPrompt,
        hfToken,
        chatModel,
        imageModel,
        videoModel,
        internetEnabled,
        mcpServers,
        toolRouterModel,
      });
      setName(data.name);
      setTagline(data.tagline);
      setSystemPrompt(data.systemPrompt);
      setHfToken(data.hfToken);
      setChatModel(data.chatModel);
      setImageModel(data.imageModel);
      setVideoModel(data.videoModel);
      setInternetEnabled(data.internetEnabled);
      setMcpServers(data.mcpServers);
      setToolRouterModel(data.toolRouterModel);
      setPersisted({
        name: data.name,
        tagline: data.tagline,
        systemPrompt: data.systemPrompt,
        hfToken: data.hfToken,
        chatModel: data.chatModel,
        imageModel: data.imageModel,
        videoModel: data.videoModel,
        internetEnabled: data.internetEnabled,
        mcpServers: data.mcpServers,
        toolRouterModel: data.toolRouterModel,
      });
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "save failed");
    } finally {
      setPending(false);
    }
  }

  function selectSection(section: CanonicalSettingsSection) {
    if (section === "diagnostics") {
      onNavigate("/diagnostics");
      return;
    }
    if (section === "models" && embedded) {
      onNavigate("/models");
      return;
    }
    setActiveSection(section);
    const url = new URL(window.location.href);
    url.searchParams.set("section", section);
    url.hash = "";
    window.history.replaceState(null, "", `${url.pathname}${url.search}`);
  }

  const visibleSections = useMemo(() => {
    const query = settingsSearch.trim().toLowerCase();
    const availableSections = SETTINGS_SECTIONS.filter(
      (section) => section.id !== "devices" || client.connections.mobilePairing,
    );
    if (!query) return availableSections;
    return availableSections.filter(
      (section) => `${section.label} ${section.description}`.toLowerCase().includes(query),
    );
  }, [client.connections.mobilePairing, settingsSearch]);
  const effectiveActiveSection =
    !client.connections.mobilePairing && activeSection === "devices" ? "general" : activeSection;
  const activeSectionDetails =
    visibleSections.find((section) => section.id === effectiveActiveSection) ?? SETTINGS_SECTIONS[0];

  const settingsContent = (
    <div className="flex h-full min-h-0 flex-1 flex-col sm:flex-row">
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

              <nav aria-label="Settings sections" className="app-horizontal-scroll mt-5 flex gap-4 overflow-x-auto pb-1 sm:flex-col sm:overflow-visible sm:pb-0">
                {(["preferences", "libraries", "system"] as const).map((group) => {
                  const groupSections = visibleSections.filter((section) => section.group === group);
                  if (groupSections.length === 0) return null;
                  return (
                    <div key={group} className="flex shrink-0 flex-col gap-1 sm:gap-1.5">
                      <p className="hidden px-3 pb-1 font-mono text-[10px] uppercase tracking-[0.14em] text-muted-foreground sm:block">
                        {group === "preferences" ? "Preferences" : group === "libraries" ? "Libraries" : "System"}
                      </p>
                      <div className="flex gap-1 sm:flex-col">
                        {groupSections.map(({ id, label }) => {
                          const active = effectiveActiveSection === id;
                          const Icon = SETTINGS_ICONS[id];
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
                      </div>
                    </div>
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
            {settingsAvailable && !settingsWritable && (
              <div role="status" className="mb-6 rounded-lg border bg-muted/50 px-4 py-3 text-sm text-muted-foreground">
                Secure credential storage is not available in this desktop build yet. Settings that could overwrite credentials are read-only until Windows Credential Manager integration is installed.
              </div>
            )}
        {effectiveActiveSection === "general" && (
          <section id="general" aria-labelledby="general-content-heading" className="space-y-8">
            <div>
              <h3 id="general-content-heading" className="text-lg font-semibold tracking-[-0.02em]">Assistant identity</h3>
              <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
                Give the local assistant a name and a short description. These values are used throughout the workspace.
              </p>
            </div>
            <fieldset disabled={!settingsWritable} className="divide-y rounded-xl border disabled:opacity-60">
              <div className="grid gap-4 px-5 py-5 sm:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)] sm:items-start">
                <div>
                  <Label htmlFor="assistant-name" className="text-sm font-semibold">Assistant name</Label>
                  <p id="assistant-name-help" className="mt-1 max-w-sm text-sm leading-relaxed text-muted-foreground">
                    The name shown in chat, navigation, and generated replies.
                  </p>
                </div>
                <Input
                  id="assistant-name"
                  name="assistant_name"
                  value={name}
                  onChange={(event) => {
                    setName(event.target.value);
                    setSaved(false);
                  }}
                  autoComplete="off"
                  aria-describedby="assistant-name-help"
                />
              </div>
              <div className="grid gap-4 px-5 py-5 sm:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)] sm:items-start">
                <div>
                  <Label htmlFor="assistant-tagline" className="text-sm font-semibold">Tagline</Label>
                  <p id="assistant-tagline-help" className="mt-1 max-w-sm text-sm leading-relaxed text-muted-foreground">
                    A quiet one-line description for the assistant identity.
                  </p>
                </div>
                <Input
                  id="assistant-tagline"
                  name="assistant_tagline"
                  value={tagline}
                  onChange={(event) => {
                    setTagline(event.target.value);
                    setSaved(false);
                  }}
                  autoComplete="off"
                  aria-describedby="assistant-tagline-help"
                />
              </div>
              <div className="flex flex-col gap-3 px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <h4 className="text-sm font-semibold">Default workspace</h4>
                  <p className="mt-1 max-w-xl text-sm leading-relaxed text-muted-foreground">
                    Jinx opens in Chat so you can reach a local conversation immediately.
                  </p>
                </div>
                <Badge variant="secondary" className="w-fit shrink-0 font-mono text-xs">Chat</Badge>
              </div>
              <div className="flex flex-col gap-3 px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <h4 className="text-sm font-semibold">Startup behavior</h4>
                  <p className="mt-1 max-w-xl text-sm leading-relaxed text-muted-foreground">
                    {embedded
                      ? "The desktop app starts and manages local services when they are needed."
                      : "This self-hosted installation uses the local services you configure and start."}
                  </p>
                </div>
                <Badge variant="secondary" className="w-fit shrink-0 font-mono text-xs">
                  {embedded ? "managed desktop" : "self-hosted"}
                </Badge>
              </div>
            </fieldset>

            <div>
              <h3 className="mb-3 text-lg font-semibold tracking-[-0.02em]">Behavior</h3>
              <fieldset disabled={!settingsWritable} className="disabled:opacity-60">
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
            </div>
          </section>
        )}

        {(effectiveActiveSection === "appearance" || effectiveActiveSection === "data" || effectiveActiveSection === "updates" || effectiveActiveSection === "about") && (
          <SettingsPreferences
            section={effectiveActiveSection}
            isDesktop={embedded}
            onNavigate={onNavigate}
          />
        )}

        {effectiveActiveSection === "privacy" && (
          <section id="privacy" aria-labelledby="privacy-content-heading">
            <h3 id="privacy-content-heading" className="mb-3 text-lg font-semibold tracking-[-0.02em]">Network permissions</h3>
            <fieldset disabled={!settingsWritable} className="space-y-8 disabled:opacity-60">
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
                    disabled={!settingsWritable}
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
                    <div key={`mcp-server-${index}`} className="grid gap-4 px-5 py-5 sm:grid-cols-[minmax(10rem,0.7fr)_minmax(16rem,1.3fr)_minmax(9rem,0.8fr)_auto_auto] sm:items-end">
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
                      <div className="space-y-2">
                        <Label htmlFor={`mcp-credential-ref-${index}`}>Credential reference</Label>
                        <Input
                          id={`mcp-credential-ref-${index}`}
                          value={server.credentialRef ?? ""}
                          placeholder="optional"
                          autoComplete="off"
                          onChange={(event) => {
                            const credentialRef = event.target.value;
                            setMcpServers((current) => current.map((item, itemIndex) => itemIndex === index ? { ...item, credentialRef } : item));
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
            {client.settings.capabilities.mcpCredentialStore === "windows-credential-manager" && (
              <DesktopMcpCredentialsSection
                defaultCredentialId={mcpServers.find((server) => server.credentialRef)?.credentialRef ?? undefined}
              />
            )}
          </section>
        )}

        {effectiveActiveSection === "models" && (
          <section id="models" aria-labelledby="model-library-heading">
            <ModelLibrary
              chatModel={chatModel}
              savedChatModel={persisted.chatModel}
              onChatModelChange={(value) => {
                setChatModel(value);
                setSaved(false);
              }}
              initialChatModelInstalled={initialChatModelInstalled}
              installedChatModels={installedChatModels}
              imageModel={imageModel}
              onImageModelChange={(value) => {
                setImageModel(value);
                setSaved(false);
              }}
              imageModels={imageModels}
              imageModelsAvailable={imageModelsAvailable}
              videoModel={videoModel}
              onVideoModelChange={(value) => {
                setVideoModel(value);
                setSaved(false);
              }}
              videoModels={videoModels}
              videoModelsAvailable={videoModelsAvailable}
              hfToken={hfToken}
              onHfTokenChange={(value) => {
                setHfToken(value);
                setSaved(false);
              }}
              settingsAvailable={settingsWritable}
              downloadKind={downloadKind}
              downloadKey={downloadKey}
              onNavigate={onNavigate}
            />
            <div className="mt-10">
              <LoraLibrarySettings initialLoras={imageLoras} />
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
            <Button type="submit" disabled={pending || !settingsWritable || !isDirty} className="shrink-0">
              {pending ? "Saving…" : "Save changes"}
            </Button>
          </div>
        )}
          </form>

          {effectiveActiveSection === "characters" && (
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

          {effectiveActiveSection === "devices" && client.connections.mobilePairing && (
            <section id="devices" aria-labelledby="devices-heading" className="flex flex-col gap-5">
              <h3 id="devices-heading" className="sr-only">Paired devices</h3>
            <PairedDevicesSection />
            </section>
          )}

          {effectiveActiveSection === "diagnostics" && (
            <section aria-labelledby="diagnostics-heading" className="space-y-6">
              <div>
                <h3 id="diagnostics-heading" className="text-lg font-semibold tracking-[-0.02em]">Runtime health and repair</h3>
                <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
                  Diagnostics is a separate workspace so repairs, logs, and support bundles do not compete with durable preferences.
                </p>
              </div>
              <div className="flex flex-col gap-4 rounded-xl border px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
                <div className="flex items-start gap-3">
                  <ShieldCheck className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  <p className="max-w-xl text-sm leading-relaxed text-muted-foreground">
                    Open Diagnostics to inspect local services, GPU support, downloads, and repair actions.
                  </p>
                </div>
                <Button type="button" variant="outline" onClick={() => onNavigate("/diagnostics")} className="shrink-0">
                  Open Diagnostics <RefreshCw aria-hidden="true" />
                </Button>
              </div>
            </section>
          )}
              </div>
          </section>
        </div>
    );

  if (embedded) {
    return <div className="flex min-h-full w-full flex-col bg-background">{settingsContent}</div>;
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onNavigate("/chat");
      }}
    >
      <DialogContent
        overlayClassName="bg-black/75 supports-backdrop-filter:backdrop-blur-[2px]"
        className="flex h-[min(900px,calc(100dvh-2rem))] max-h-[calc(100dvh-2rem)] w-[min(1500px,calc(100vw-2rem))] max-w-none flex-col overflow-hidden rounded-2xl border bg-background p-0 shadow-2xl sm:max-w-[1500px] sm:flex-row"
      >
        <DialogTitle className="sr-only">Settings</DialogTitle>
        <DialogDescription className="sr-only">
          Configure durable preferences, local libraries, connections, and diagnostics.
        </DialogDescription>
        {settingsContent}
      </DialogContent>
    </Dialog>
  );
}
