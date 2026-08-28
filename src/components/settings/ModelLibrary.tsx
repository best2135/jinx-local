"use client";

import {
  Check,
  CircleAlert,
  Download,
  ExternalLink,
  HardDrive,
  Image as ImageIcon,
  KeyRound,
  MessageSquare,
  Search,
  ShieldCheck,
  Video,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { useGeneration } from "@/components/GenerationProvider";
import { InstalledModelPicker } from "@/components/InstalledModelPicker";
import { ProgressBar } from "@/components/ProgressBar";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import type { ModelInfo, ModelKind } from "@/lib/api";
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
}: ModelLibraryProps) {
  const { models } = useGeneration();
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
      <section aria-labelledby="model-library-heading" className="flex flex-col gap-5">
        <div className="flex flex-col gap-2">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h3 id="model-library-heading" className="text-xl font-semibold tracking-[-0.025em]">Model Library</h3>
              <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
                Choose what Jinx can run here. Installations stay on this computer; source and license guidance is shown before every download.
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
                  hfTokenSaved={Boolean(hfToken.trim())}
                  onChatModelChange={onChatModelChange}
                  chatModel={chatModel}
                />
              ) : (
                <div className="grid min-h-[22rem] place-items-center px-6 text-center text-sm text-muted-foreground">Choose a model to see its details.</div>
              )}
            </div>
          </div>
        </div>
      </section>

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
                  emptyMessage="No chat models are installed yet. Add one below."
                  disabled={!settingsAvailable}
                  menuPlacement="below"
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
              <ChatModelInstall chatModel={chatModel} onChatModelChange={onChatModelChange} disabled={!settingsAvailable} />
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
            />
            <SettingsModelSelector
              kind="video"
              models={videoModels}
              selectedKey={videoModel}
              onSelectionChange={onVideoModelChange}
              available={videoModelsAvailable}
              disabled={!settingsAvailable}
            />
          </div>
        </div>
      </section>

      <section aria-labelledby="download-access-heading" className="flex flex-col gap-4">
        <div>
          <h3 id="download-access-heading" className="text-lg font-semibold tracking-[-0.02em]">Download access</h3>
          <p id="hf-token-help" className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
            Only gated Hugging Face downloads need a token. It is stored with your local settings and never sent to inference services.
          </p>
        </div>
        <div className="flex flex-col gap-3 rounded-xl border px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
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
        </div>
      </section>

    </div>
  );
}
