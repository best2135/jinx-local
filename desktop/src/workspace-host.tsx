import {
  Activity,
  Archive,
  ArchiveRestore,
  Download,
  Image as ImageIcon,
  Library,
  MessageSquare,
  Settings,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";

import { ChatRailSlotProvider, useChatRailSlot } from "@/components/ChatRailSlot";
import { GenerationProvider } from "@/components/GenerationProvider";
import { JinxClientProvider } from "@/components/JinxClientProvider";
import { DiagnosticsWorkspace } from "@/components/workspaces/DiagnosticsWorkspace";
import { ArchiveWorkspace } from "@/components/workspaces/ArchiveWorkspace";
import { BackupWorkspace } from "@/components/workspaces/BackupWorkspace";
import { ChatWorkspace } from "@/components/workspaces/ChatWorkspace";
import { DownloadsProvider, DownloadsWorkspace, useDownloadsQueue, type DownloadsActivity } from "@/components/workspaces/DownloadsWorkspace";
import { ImageWorkspace } from "@/components/workspaces/ImageWorkspace";
import { SettingsWorkspace } from "@/components/workspaces/SettingsWorkspace";
import { ModelLibraryWorkspace } from "@/components/settings/ModelLibrary";
import { WorkspaceHeader } from "@/components/layout/WorkspaceHeader";
import {
  WorkspaceMobileBrand,
  WorkspaceMobileNavigation,
  WorkspaceRail,
  type WorkspaceNavigationItem,
} from "@/components/layout/WorkspaceRail";
import { ThemeToggle } from "@/components/ThemeToggle";
import { Button } from "@/components/ui/button";
import { UpdateSurface } from "./update";
import type { NativeFileDialogBridge } from "./native-file-dialog";
import type { JinxClient } from "@/lib/jinx-client/port";
import type {
  DesktopHandshake,
  JinxCharacterInfo,
  JinxImageLoraInfo,
  JinxModelInfo,
  JinxSettings,
  ModelCatalogSnapshot,
} from "@/lib/jinx-client/types";
import { catalogEntryToModel, parseNavigation, type DesktopSettingsSection, type DesktopWorkspace } from "./workspace-model";

export type { DesktopWorkspace } from "./workspace-model";
export type DesktopRuntimeState = "starting" | "ready" | "degraded" | "incompatible" | "failed";

export interface DesktopWorkspaceHostProps {
  client: JinxClient;
  handshake: DesktopHandshake;
  runtimeState: DesktopRuntimeState;
  runtimeDetail: string;
  onRetryRuntime?: () => void;
  onActivityChange?: (activity: DownloadsActivity) => void;
  nativeDialogs?: NativeFileDialogBridge;
}

interface WorkspaceBootstrap {
  settings: JinxSettings;
  settingsAvailable: boolean;
  chatModels: JinxModelInfo[];
  imageModels: JinxModelInfo[];
  imageModelsAvailable: boolean;
  imageLoras: JinxImageLoraInfo[];
  catalogImageModels: JinxModelInfo[];
  catalogVideoModels: JinxModelInfo[];
  characters: JinxCharacterInfo[];
  charactersAvailable: boolean;
  catalog: ModelCatalogSnapshot | null;
}

const EMPTY_SETTINGS: JinxSettings = {
  name: "Jinx",
  tagline: "a local mind with a sharp edge.",
  systemPrompt: "",
  hfToken: "",
  chatModel: "",
  imageModel: "",
  videoModel: "",
  internetEnabled: false,
  mcpServers: [],
  toolRouterModel: "qwen3.5:9b",
  defaultCharacterId: null,
};

const NAV_ITEMS: WorkspaceNavigationItem[] = [
  { id: "chat", label: "Chat", Icon: MessageSquare },
  { id: "studio", label: "Images", Icon: ImageIcon },
  { id: "archive", label: "Archive", Icon: Archive },
  { id: "models", label: "Model Library", Icon: Library },
  { id: "backup", label: "Backup", Icon: ArchiveRestore },
  { id: "downloads", label: "Downloads", Icon: Download },
  { id: "settings", label: "Settings", Icon: Settings },
  { id: "diagnostics", label: "Diagnostics", Icon: Activity },
];

function fallbackChatModel(key: string) {
  return {
    key,
    label: key,
    hint: "Installed chat model reported by the local settings.",
    type: "chat",
    installed: true,
    size_gb: null,
    license: null,
    license_note: null,
    source_url: null,
    downloadable: false,
    capabilities: ["chat"],
    negative_prompt_supported: false,
    default_negative_prompt: null,
  };
}

async function loadWorkspaceBootstrap(client: JinxClient): Promise<WorkspaceBootstrap> {
  const [settingsResult, imageModelsResult, loraResult, charactersResult, catalogResult] = await Promise.allSettled([
    client.settings.get(),
    client.image.listModels(),
    client.image.listLoras(),
    client.characters.list(),
    client.modelCatalog.get(),
  ]);

  const settingsAvailable = settingsResult.status === "fulfilled";
  const settings = settingsAvailable ? settingsResult.value : EMPTY_SETTINGS;
  const imageModelsAvailable = imageModelsResult.status === "fulfilled";
  const imageModels = imageModelsAvailable ? imageModelsResult.value.models : [];
  const imageLoras = loraResult.status === "fulfilled" ? loraResult.value.loras : [];
  const charactersAvailable = charactersResult.status === "fulfilled";
  const characters = charactersAvailable ? charactersResult.value.characters : [];
  const catalog = catalogResult.status === "fulfilled" ? catalogResult.value : null;
  const catalogModels = catalog?.status === "verified"
    ? catalog.entries.filter((entry) => entry.kind === "chat" || entry.kind === "image").map(catalogEntryToModel)
    : [];
  const catalogImageModels = catalog?.status === "verified"
    ? catalog.entries.filter((entry) => entry.kind === "image").map(catalogEntryToModel)
    : [];
  const catalogVideoModels = catalog?.status === "verified"
    ? catalog.entries.filter((entry) => entry.kind === "video").map(catalogEntryToModel)
    : [];
  const catalogChatModels = catalogModels.filter((model) => model.capabilities.includes("chat") || model.type === "chat");
  const chatModels = catalogChatModels.length
    ? catalogChatModels
    : settings.chatModel
      ? [fallbackChatModel(settings.chatModel)]
      : [];

  return {
    settings,
    settingsAvailable,
    chatModels,
    imageModels,
    imageModelsAvailable,
    imageLoras,
    catalogImageModels,
    catalogVideoModels,
    characters,
    charactersAvailable,
    catalog,
  };
}

function runtimeLabel(state: DesktopRuntimeState) {
  if (state === "ready") return "Runtime ready";
  if (state === "degraded") return "Runtime limited";
  if (state === "incompatible") return "Runtime incompatible";
  if (state === "failed") return "Runtime needs attention";
  return "Starting local runtime";
}

function RuntimeIndicator({ state, detail, onDiagnostics }: { state: DesktopRuntimeState; detail: string; onDiagnostics: () => void }) {
  const tone = state === "ready" ? "text-foreground" : state === "degraded" ? "text-muted-foreground" : "text-destructive";
  return (
    <div className="flex min-w-0 items-center gap-2 text-xs" role="status" aria-live="polite">
      <span className={`desktop-runtime-dot ${state}`} aria-hidden="true" />
      <span className={`hidden truncate font-medium ${tone} sm:inline`} title={detail}>{runtimeLabel(state)}</span>
      {state !== "ready" && (
        <Button type="button" variant="ghost" size="sm" className="hidden h-8 shrink-0 px-2 text-xs sm:inline-flex" onClick={onDiagnostics}>
          View details
        </Button>
      )}
    </div>
  );
}

function DownloadsIndicator({ onOpen }: { onOpen: () => void }) {
  const { snapshot } = useDownloadsQueue();
  // ``active_transfer_count`` already includes queued and running transfers;
  // adding the visible queued rows here would count them twice.
  const count = snapshot.active_transfer_count;
  return (
    <Button type="button" variant="ghost" size="sm" className="h-9 gap-1.5 px-2 text-xs" onClick={onOpen} aria-label={`Downloads${count ? `, ${count} in queue` : ""}`}>
      <Download className="size-3.5" />
      <span className="hidden sm:inline">Downloads</span>
      {count ? <span className="min-w-5 rounded-full bg-primary px-1.5 py-0.5 text-center font-mono text-[10px] text-primary-foreground">{count}</span> : null}
    </Button>
  );
}

function DesktopWorkspaceFrame({
  active,
  onNavigate,
  runtimeState,
  runtimeDetail,
  onRetryRuntime,
  children,
}: {
  active: DesktopWorkspace;
  onNavigate: (view: DesktopWorkspace) => void;
  runtimeState: DesktopRuntimeState;
  runtimeDetail: string;
  onRetryRuntime?: () => void;
  children: ReactNode;
}) {
  const { setSlot } = useChatRailSlot();
  const activeLabel = NAV_ITEMS.find((item) => item.id === active)?.label ?? "Jinx";

  return (
    <div className="desktop-product-shell flex min-h-0 flex-1 flex-col bg-background text-foreground md:flex-row">
      <a className="skip-link" href="#main-content">skip to content</a>
      <WorkspaceRail
        items={NAV_ITEMS}
        activeId={active}
        onNavigate={(id) => onNavigate(id as DesktopWorkspace)}
        onHome={() => onNavigate("chat")}
        settingsId="settings"
        chatSlotRef={setSlot}
      />
      <div className="flex min-w-0 flex-1 flex-col">
        <WorkspaceHeader
          mobileBrand={<WorkspaceMobileBrand onClick={() => onNavigate("chat")} />}
          mobileNavigation={<WorkspaceMobileNavigation items={NAV_ITEMS} activeId={active} onNavigate={(id) => onNavigate(id as DesktopWorkspace)} />}
          start={<span className="sr-only">{activeLabel}</span>}
          end={(
            <>
              <RuntimeIndicator state={runtimeState} detail={runtimeDetail} onDiagnostics={() => onNavigate("diagnostics")} />
              <DownloadsIndicator onOpen={() => onNavigate("downloads")} />
              {runtimeState !== "ready" && onRetryRuntime ? <Button type="button" variant="outline" size="sm" className="hidden h-9 sm:inline-flex" onClick={onRetryRuntime}>Retry runtime</Button> : null}
              <ThemeToggle />
            </>
          )}
        />
        <main id="main-content" tabIndex={-1} className="app-main desktop-workspace-main min-h-0 flex-1 overflow-y-auto">{children}</main>
      </div>
    </div>
  );
}

function WorkspaceLoading() {
  return <div className="flex min-h-[22rem] items-center justify-center px-6"><div className="flex items-center gap-3 text-sm text-muted-foreground" role="status"><span className="desktop-runtime-dot starting" aria-hidden="true" />Reading local workspace…</div></div>;
}

function DesktopWorkspaceContent({
  view,
  section,
  bootstrap,
  handshake,
  onNavigate,
  nativeDialogs,
}: {
  view: DesktopWorkspace;
  section: DesktopSettingsSection;
  bootstrap: WorkspaceBootstrap;
  handshake: DesktopHandshake;
  onNavigate: (path: string) => void;
  nativeDialogs?: NativeFileDialogBridge;
}) {
  if (view === "diagnostics") {
    return <><DiagnosticsWorkspace nativeSaveSupportBundle={nativeDialogs?.saveSupportBundle} /><div className="mx-auto w-full max-w-[1080px] px-4 pb-8 sm:px-6 lg:px-8"><UpdateSurface /></div></>;
  }
  if (view === "downloads") return <DownloadsWorkspace />;
  if (view === "models") {
    const signedCatalog = bootstrap.catalog?.status === "verified";
    return <ModelLibraryWorkspace
      initialSettings={bootstrap.settings}
      settingsAvailable={bootstrap.settingsAvailable}
      installedChatModels={signedCatalog ? bootstrap.chatModels.filter((model) => model.installed) : []}
      imageModels={signedCatalog ? bootstrap.catalogImageModels.filter((model) => model.installed) : []}
      imageModelsAvailable={signedCatalog}
      imageLoras={bootstrap.imageLoras}
      videoModels={signedCatalog && handshake.capabilities.video.status === "supported" ? bootstrap.catalogVideoModels.filter((model) => model.installed) : []}
      videoModelsAvailable={signedCatalog && handshake.capabilities.video.status === "supported"}
      onNavigate={onNavigate}
    />;
  }
  if (view === "backup") return <BackupWorkspace onDownload={nativeDialogs?.saveBackup} onPickFile={nativeDialogs?.pickBackup} />;
  if (view === "archive") return <ArchiveWorkspace onNavigate={(path) => onNavigate(path)} supportsVideo={false} />;
  if (view === "studio") {
    return <div className="app-page mx-auto flex w-full max-w-[1400px] flex-1 flex-col"><ImageWorkspace models={bootstrap.imageModels} modelLoadError={bootstrap.imageModelsAvailable ? null : "The local image model service could not be reached. Check Diagnostics and try again."} preferredModelKey={bootstrap.settings.imageModel} loraCatalog={bootstrap.imageLoras} maxLoraStackSize={4} onNavigate={() => onNavigate("/settings?section=models")} />{handshake.capabilities.video.status === "supported" ? <p className="mt-4 border-t pt-3 text-xs text-muted-foreground">Video is installed in this runtime but remains hidden from the beta navigation until its release audit is complete.</p> : null}</div>;
  }
  if (view === "settings") {
    return <SettingsWorkspace initialName={bootstrap.settings.name} initialTagline={bootstrap.settings.tagline} initialSystemPrompt={bootstrap.settings.systemPrompt} initialHfToken={bootstrap.settings.hfToken} initialChatModel={bootstrap.settings.chatModel || bootstrap.chatModels.find((model) => model.installed)?.key || ""} initialImageModel={bootstrap.settings.imageModel} initialVideoModel="" initialInternetEnabled={bootstrap.settings.internetEnabled} initialMcpServers={bootstrap.settings.mcpServers} initialToolRouterModel={bootstrap.settings.toolRouterModel} initialChatModelInstalled={bootstrap.chatModels.some((model) => model.installed && model.key === bootstrap.settings.chatModel)} installedChatModels={bootstrap.chatModels.filter((model) => model.installed)} settingsAvailable={bootstrap.settingsAvailable} imageModels={bootstrap.imageModels} imageModelsAvailable={bootstrap.imageModelsAvailable} imageLoras={bootstrap.imageLoras} videoModels={[]} videoModelsAvailable={false} initialCharacters={bootstrap.characters} initialDefaultCharacterId={bootstrap.settings.defaultCharacterId} charactersAvailable={bootstrap.charactersAvailable} initialSection={section} onNavigate={onNavigate} embedded />;
  }
  return <ChatWorkspace userName="you" assistantName={bootstrap.settings.name || "Jinx"} initialModels={bootstrap.chatModels} defaultModel={bootstrap.settings.chatModel || bootstrap.chatModels.find((model) => model.installed)?.key || ""} modelsError={bootstrap.chatModels.length ? null : "No installed chat model is available. Open Model Library to install one."} initialImageModels={bootstrap.imageModels} defaultImageModel={bootstrap.settings.imageModel || bootstrap.imageModels.find((model) => model.installed)?.key || ""} imageModelsError={bootstrap.imageModelsAvailable ? null : "The local image model service could not be reached."} internetEnabledByDefault={bootstrap.settings.internetEnabled} initialCharacters={bootstrap.characters} defaultCharacterId={bootstrap.settings.defaultCharacterId} onNavigate={(path) => onNavigate(path)} />;
}

function DesktopWorkspaceProviders({
  client,
  onActivityChange,
  children,
}: {
  client: JinxClient;
  onActivityChange?: (activity: DownloadsActivity) => void;
  children: ReactNode;
}) {
  return <JinxClientProvider client={client}><DownloadsProvider client={client} onActivityChange={onActivityChange}><GenerationProvider><ChatRailSlotProvider>{children}</ChatRailSlotProvider></GenerationProvider></DownloadsProvider></JinxClientProvider>;
}

export function DesktopWorkspaceHost({ client, handshake, runtimeState, runtimeDetail, onRetryRuntime, onActivityChange, nativeDialogs }: DesktopWorkspaceHostProps) {
  const [view, setView] = useState<DesktopWorkspace>("chat");
  const [settingsSection, setSettingsSection] = useState<DesktopSettingsSection>("general");
  const [bootstrap, setBootstrap] = useState<WorkspaceBootstrap | null>(null);
  const [bootstrapError, setBootstrapError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    queueMicrotask(() => {
      if (!cancelled) {
        setBootstrap(null);
        setBootstrapError(null);
      }
    });
    void loadWorkspaceBootstrap(client).then((next) => {
      if (!cancelled) setBootstrap(next);
    }).catch((cause) => {
      if (!cancelled) setBootstrapError(cause instanceof Error ? cause.message : "couldn't load the local workspace");
    });
    return () => { cancelled = true; };
  }, [client]);

  const navigate = useCallback((path: string) => {
    const next = parseNavigation(path);
    setView(next.view);
    if (next.section) setSettingsSection(next.section);
  }, []);

  const navigateView = useCallback((next: DesktopWorkspace) => {
    setView(next);
    if (next === "settings" && settingsSection === "system") setSettingsSection("general");
  }, [settingsSection]);

  const content = useMemo(() => {
    if (bootstrapError) return <div className="mx-auto flex min-h-[22rem] w-full max-w-[64rem] flex-col items-start justify-center gap-3 px-6"><p className="text-sm text-destructive" role="alert">{bootstrapError}</p><Button type="button" variant="outline" onClick={() => { setBootstrapError(null); setBootstrap(null); void loadWorkspaceBootstrap(client).then(setBootstrap).catch((cause) => setBootstrapError(cause instanceof Error ? cause.message : "couldn't load the local workspace")); }}>Try again</Button></div>;
    if (!bootstrap) return <WorkspaceLoading />;
    return <DesktopWorkspaceContent view={view} section={settingsSection} bootstrap={bootstrap} handshake={handshake} onNavigate={navigate} nativeDialogs={nativeDialogs} />;
  }, [bootstrap, bootstrapError, client, handshake, navigate, nativeDialogs, settingsSection, view]);

  return <DesktopWorkspaceProviders client={client} onActivityChange={onActivityChange}><DesktopWorkspaceFrame active={view} onNavigate={navigateView} runtimeState={runtimeState} runtimeDetail={runtimeDetail} onRetryRuntime={onRetryRuntime}>{content}</DesktopWorkspaceFrame></DesktopWorkspaceProviders>;
}
