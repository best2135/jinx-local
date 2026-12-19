"use client";

import { startTransition, useEffect, useRef, useState, ViewTransition } from "react";
import { createPortal } from "react-dom";
import {
  ArrowUp,
  Bot,
  FileImage,
  Globe2,
  Image as ImageIcon,
  ImagePlus,
  Library,
  Loader2,
  Paperclip,
  Plus,
  Search,
  Upload,
  WandSparkles,
  X,
} from "lucide-react";

import { Artifact } from "@/components/chat/Artifact";

import { ChatModelPicker } from "@/components/ChatModelPicker";
import { ChatSessionItem, type ChatSessionSummary } from "@/components/ChatSessionItem";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { ModelPicker } from "@/components/ModelPicker";
import { Logomark } from "@/components/Logomark";
import { MarkdownMessage } from "@/components/MarkdownMessage";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput } from "@/components/ui/input-group";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { cn } from "@/lib/utils";
import { characterAvatarUrl } from "@/lib/character-avatar";
import { useMediaQuery } from "@/lib/use-media-query";
import type { CharacterInfo, ChatAttachment, ModelInfo } from "@/lib/api";
import { consumeChatImageDraft, loadChatContext, loadVisualPreference, saveVisualPreference } from "@/lib/chat-storage";
import { useChatRailSlot } from "@/components/ChatRailSlot";
import { isChatWorkflowId, type ChatWorkflowId } from "@/lib/workflows";

type InlineImageAttachment = ChatAttachment & { image_base64?: string };

type ImageMode = "auto" | "image_generate" | "image_edit";

interface ComposerImage {
  id: string;
  name: string;
  mimeType: string;
  dataBase64: string;
  dataUrl: string;
  sourceGenerationId?: string;
}

interface InputImagePreview {
  name: string;
  mimeType: string;
  dataUrl?: string;
  sourceGenerationId?: string;
}

interface Message {
  id: string;
  role: "user" | "assistant";
  text: string;
  time: string;
  attachment?: InlineImageAttachment;
  inputImages?: InputImagePreview[];
  imageError?: string;
}

interface SessionMessage {
  role: string;
  message: string;
  created_at: string;
  attachment?: unknown;
}

function CharacterAvatar({
  characterId,
  name,
  updatedAt,
  className,
  onView,
}: {
  characterId: string;
  name: string;
  updatedAt?: string | null;
  className?: string;
  onView?: () => void;
}) {
  const avatar = (
    <Avatar className={className}>
      {updatedAt !== null && (
        <AvatarImage src={characterAvatarUrl(characterId, updatedAt)} alt={`${name} profile picture`} />
      )}
      <AvatarFallback>{name.trim().slice(0, 1).toUpperCase() || <Bot className="size-3.5" />}</AvatarFallback>
    </Avatar>
  );
  if (!onView || !updatedAt) return avatar;
  return (
    <button
      type="button"
      onClick={onView}
      aria-label={`View ${name}’s profile picture`}
      className="rounded-full outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
    >
      {avatar}
    </button>
  );
}

function timestamp(iso?: string) {
  return new Date(iso ?? Date.now()).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

async function readJson(response: Response): Promise<Record<string, unknown>> {
  return response.json().catch(() => ({})) as Promise<Record<string, unknown>>;
}

async function readChatStream(
  response: Response,
  onStatus: (status: string) => void,
  onToken: (token: string) => void,
): Promise<Record<string, unknown>> {
  if (!response.body) throw new Error("chat stream was unavailable");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let completed: Record<string, unknown> | null = null;

  function consumeBlock(block: string) {
    const payload = block
      .split(/\r?\n/)
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trimStart())
      .join("\n");
    if (!payload) return;
    const event = JSON.parse(payload) as Record<string, unknown>;
    if (typeof event.error === "string") throw new Error(event.error);
    if (typeof event.status === "string") onStatus(event.status);
    if (typeof event.token === "string" && event.token) onToken(event.token);
    if (event.done === true) completed = event;
  }

  while (true) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value, { stream: !done });
    const blocks = buffer.split(/\r?\n\r?\n/);
    buffer = blocks.pop() ?? "";
    for (const block of blocks) consumeBlock(block);
    if (done) break;
  }
  if (buffer.trim()) consumeBlock(buffer);
  if (!completed) throw new Error("chat stream ended before the answer was ready");
  return completed;
}

function responseError(data: Record<string, unknown>, fallback: string) {
  return typeof data.error === "string" && data.error ? data.error : fallback;
}

function isAbortError(error: unknown) {
  return error instanceof DOMException && error.name === "AbortError";
}

function parseImageAttachment(value: unknown): InlineImageAttachment | undefined {
  if (!value || typeof value !== "object") return undefined;
  const candidate = value as Partial<InlineImageAttachment>;
  if (
    (candidate.kind !== "image" && candidate.kind !== "video") ||
    typeof candidate.generation_id !== "string" ||
    !candidate.generation_id ||
    typeof candidate.prompt !== "string" ||
    typeof candidate.model !== "string"
  ) {
    return undefined;
  }
  return {
    kind: candidate.kind,
    generation_id: candidate.generation_id,
    prompt: candidate.prompt,
    model: candidate.model,
    ...(typeof candidate.image_base64 === "string" && candidate.image_base64
      ? { image_base64: candidate.image_base64 }
      : {}),
    ...(candidate.mode === "image-to-image" ? { mode: "image-to-image" as const } : {}),
    ...(typeof candidate.reference_message === "string" && candidate.reference_message
      ? { reference_message: candidate.reference_message }
      : {}),
  };
}

function parseInputAttachments(value: unknown): InputImagePreview[] | undefined {
  if (!value || typeof value !== "object") return undefined;
  const candidate = value as { kind?: unknown; images?: unknown };
  if (candidate.kind !== "input_images" || !Array.isArray(candidate.images)) return undefined;
  const images = candidate.images.flatMap((item) => {
    if (!item || typeof item !== "object") return [];
    const image = item as Record<string, unknown>;
    if (typeof image.name !== "string" || typeof image.mime_type !== "string") return [];
    return [
      {
        name: image.name,
        mimeType: image.mime_type,
        ...(typeof image.source_generation_id === "string" ? { sourceGenerationId: image.source_generation_id } : {}),
      },
    ];
  });
  return images.length ? images : undefined;
}

interface ArchiveImage {
  id: string;
  kind: "image";
  prompt: string;
  model: string;
  created_at: string;
}

function parseSessionSummary(value: unknown): ChatSessionSummary | null {
  if (!value || typeof value !== "object") return null;
  const candidate = value as Partial<ChatSessionSummary>;
  if (
    typeof candidate.id !== "string" ||
    !candidate.id ||
    typeof candidate.title !== "string" ||
    typeof candidate.updated_at !== "string" ||
    typeof candidate.model !== "string"
  ) {
    return null;
  }
  return {
    id: candidate.id,
    title: candidate.title,
    updated_at: candidate.updated_at,
    model: candidate.model,
    workflow: isChatWorkflowId(candidate.workflow) ? candidate.workflow : "general",
    pinned: candidate.pinned === true,
    snippet: typeof candidate.snippet === "string" && candidate.snippet ? candidate.snippet : null,
    internet_enabled: typeof candidate.internet_enabled === "boolean" ? candidate.internet_enabled : null,
    character_id: typeof candidate.character_id === "string" ? candidate.character_id : null,
    character_name: typeof candidate.character_name === "string" ? candidate.character_name : null,
    character_locked: candidate.character_locked === true,
  };
}

function sortSessions(sessions: ChatSessionSummary[]) {
  return [...sessions].sort((left, right) => {
    if (left.pinned !== right.pinned) return left.pinned ? -1 : 1;
    return new Date(right.updated_at).getTime() - new Date(left.updated_at).getTime();
  });
}

interface ChatClientProps {
  userName: string;
  assistantName: string;
  initialModels: ModelInfo[];
  defaultModel: string;
  modelsError: string | null;
  initialImageModels: ModelInfo[];
  defaultImageModel: string;
  imageModelsError: string | null;
  internetEnabledByDefault: boolean;
  initialCharacters: CharacterInfo[];
  defaultCharacterId: string | null;
}

export function ChatClient({
  userName,
  assistantName,
  initialModels,
  defaultModel,
  modelsError,
  initialImageModels,
  defaultImageModel,
  imageModelsError,
  internetEnabledByDefault,
  initialCharacters,
  defaultCharacterId,
}: ChatClientProps) {
  const [sessions, setSessions] = useState<ChatSessionSummary[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [sessionsLoading, setSessionsLoading] = useState(true);
  const [sessionsSearching, setSessionsSearching] = useState(false);
  const [sessionsError, setSessionsError] = useState<string | null>(null);
  const [sessionActionError, setSessionActionError] = useState<string | null>(null);
  const [sessionSearch, setSessionSearch] = useState("");
  const [conversationLoading, setConversationLoading] = useState(false);
  const [creatingSession, setCreatingSession] = useState(false);
  const [deletingSessionId, setDeletingSessionId] = useState<string | null>(null);
  const [mutatingSessionId, setMutatingSessionId] = useState<string | null>(null);
  const [sessionToDelete, setSessionToDelete] = useState<ChatSessionSummary | null>(null);
  const [pending, setPending] = useState(false);
  const [activityStatus, setActivityStatus] = useState<string | null>(null);
  const [streamingReply, setStreamingReply] = useState("");
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);

  const [selectedModel, setSelectedModel] = useState(defaultModel);
  const [workflow, setWorkflow] = useState<ChatWorkflowId>("general");
  const [imageModel, setImageModel] = useState(defaultImageModel);
  const [imageMode, setImageMode] = useState<ImageMode>("auto");
  const [composerImages, setComposerImages] = useState<ComposerImage[]>([]);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [viewedAvatar, setViewedAvatar] = useState<{ characterId: string; name: string; updatedAt: string } | null>(null);
  const [libraryImages, setLibraryImages] = useState<ArchiveImage[]>([]);
  const [libraryLoading, setLibraryLoading] = useState(false);
  const [libraryError, setLibraryError] = useState<string | null>(null);
  const [visualsEnabled, setVisualsEnabled] = useState(false);
  const [internetEnabled, setInternetEnabled] = useState(internetEnabledByDefault);
  const [internetOverride, setInternetOverride] = useState<boolean | null>(null);
  const [visualsHydrated, setVisualsHydrated] = useState(false);
  const [modelUpdatePending, setModelUpdatePending] = useState(false);
  const [modelError, setModelError] = useState<string | null>(null);
  const [characters, setCharacters] = useState(initialCharacters);
  const [webDefaultCharacterId, setWebDefaultCharacterId] = useState(defaultCharacterId);
  const [selectedCharacterId, setSelectedCharacterId] = useState<string | null>(defaultCharacterId);
  const [selectedCharacterName, setSelectedCharacterName] = useState<string | null>(
    initialCharacters.find((character) => character.id === defaultCharacterId)?.name ?? null,
  );
  const [characterLocked, setCharacterLocked] = useState(false);
  const [characterUpdatePending, setCharacterUpdatePending] = useState(false);
  const [branchingMessageIndex, setBranchingMessageIndex] = useState<number | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const idRef = useRef(0);
  const activeSessionRef = useRef<string | null>(null);
  const conversationRequestIdRef = useRef(0);
  const conversationAbortRef = useRef<AbortController | null>(null);
  const sessionsRequestIdRef = useRef(0);
  const sessionsAbortRef = useRef<AbortController | null>(null);
  const sessionSearchTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const revealTargetRef = useRef("");
  const revealLengthRef = useRef(0);
  const revealTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const revealWaitersRef = useRef<Array<() => void>>([]);
  const autoFollowRef = useRef(true);
  const sendInFlightRef = useRef(false);

  function stopRevealTimer() {
    if (revealTimerRef.current) clearInterval(revealTimerRef.current);
    revealTimerRef.current = null;
  }

  function resolveRevealWaiters() {
    const waiters = revealWaitersRef.current.splice(0);
    waiters.forEach((resolve) => resolve());
  }

  function resetStreamingReply() {
    stopRevealTimer();
    revealTargetRef.current = "";
    revealLengthRef.current = 0;
    setStreamingReply("");
    resolveRevealWaiters();
  }

  function startRevealTimer() {
    if (revealTimerRef.current) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      revealLengthRef.current = revealTargetRef.current.length;
      setStreamingReply(revealTargetRef.current);
      resolveRevealWaiters();
      return;
    }
    revealTimerRef.current = setInterval(() => {
      const remaining = revealTargetRef.current.length - revealLengthRef.current;
      if (remaining <= 0) {
        stopRevealTimer();
        resolveRevealWaiters();
        return;
      }
      revealLengthRef.current += Math.min(8, Math.max(1, Math.ceil(remaining / 10)));
      setStreamingReply(revealTargetRef.current.slice(0, revealLengthRef.current));
    }, 20);
  }

  function queueReplyToken(token: string) {
    revealTargetRef.current += token;
    setActivityStatus(null);
    startRevealTimer();
  }

  function finishReplyReveal(fullReply: string): Promise<void> {
    if (revealTargetRef.current !== fullReply) revealTargetRef.current = fullReply;
    if (revealLengthRef.current >= revealTargetRef.current.length) return Promise.resolve();
    return new Promise((resolve) => {
      revealWaitersRef.current.push(resolve);
      startRevealTimer();
    });
  }

  useEffect(() => () => stopRevealTimer(), []);

  useEffect(() => {
    if (!autoFollowRef.current) return;
    const frame = requestAnimationFrame(() => {
      const list = listRef.current;
      if (!list) return;
      const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      list.scrollTo({
        top: list.scrollHeight,
        behavior: reduceMotion || streamingReply ? "auto" : "smooth",
      });
    });
    return () => cancelAnimationFrame(frame);
  }, [messages.length, pending, streamingReply]);
  const sessionSearchRef = useRef("");
  const modelUpdateInFlightRef = useRef(false);
  const modelOverrideRef = useRef(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const { slot: railSlot } = useChatRailSlot();
  const isDesktopRail = useMediaQuery("(min-width: 768px)");

  const hasInstalledImageModel = initialImageModels.some((model) => model.installed);

  const resetImageComposer = () => {
    setImageMode("auto");
    setComposerImages([]);
  };

  const removeComposerImage = (id: string) => {
    setComposerImages((current) => {
      const next = current.filter((image) => image.id !== id);
      if (!next.length) setImageMode("auto");
      return next;
    });
  };

  useEffect(() => {
    let cancelled = false;
    let enabled = hasInstalledImageModel;
    enabled = loadVisualPreference(enabled);
    queueMicrotask(() => {
      if (cancelled) return;
      setVisualsEnabled(enabled && hasInstalledImageModel);
      setVisualsHydrated(true);
    });
    return () => {
      cancelled = true;
    };
  }, [hasInstalledImageModel]);

  useEffect(() => {
    if (!visualsHydrated) return;
    saveVisualPreference(visualsEnabled);
  }, [visualsEnabled, visualsHydrated]);

  useEffect(() => {
    const draft = consumeChatImageDraft();
    if (!draft) return;
    let cancelled = false;
    queueMicrotask(() => {
      if (cancelled) return;
      setDraft(draft.prompt);
      setImageMode(draft.mode);
    });
    if (!draft.generationId) return () => {
      cancelled = true;
    };

    void (async () => {
      try {
        const response = await fetch(`/api/archive/${encodeURIComponent(draft.generationId!)}/file`);
        if (!response.ok) throw new Error("couldn't load that archive image");
        const blob = await response.blob();
        const dataUrl = await readFileAsDataUrl(new File([blob], `${draft.generationId}.png`, { type: blob.type || "image/png" }));
        if (cancelled) return;
        const comma = dataUrl.indexOf(",");
        if (comma < 0) throw new Error("couldn't read that archive image");
        setComposerImages([{
          id: draft.generationId!,
          name: "archive image",
          mimeType: blob.type || "image/png",
          dataBase64: dataUrl.slice(comma + 1),
          dataUrl,
          sourceGenerationId: draft.generationId,
        }]);
      } catch (draftError) {
        if (!cancelled) setError(draftError instanceof Error ? draftError.message : "couldn't load that archive image");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  function openAvatarView(characterId: string, name: string, updatedAt?: string | null) {
    if (!updatedAt) return;
    setViewedAvatar({ characterId, name, updatedAt });
  }

  function nextId() {
    idRef.current += 1;
    return `m${idRef.current}`;
  }

  function scrollToStart() {
    requestAnimationFrame(() => {
      listRef.current?.scrollTo({ top: 0, behavior: "auto" });
    });
  }

  function readFileAsDataUrl(file: File): Promise<string> {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result ?? ""));
      reader.onerror = () => reject(new Error(`couldn't read ${file.name}`));
      reader.readAsDataURL(file);
    });
  }

  async function addFiles(files: FileList | File[]) {
    const nextFiles = Array.from(files).filter((file) => file.type.startsWith("image/"));
    if (!nextFiles.length) {
      setError("Choose an image file to attach.");
      return;
    }
    if (composerImages.length + nextFiles.length > 4) {
      setError("Attach up to four images per message.");
      return;
    }

    try {
      const additions: ComposerImage[] = [];
      for (const file of nextFiles) {
        if (file.size > 12 * 1024 * 1024) {
          throw new Error(`${file.name} is larger than 12 MB.`);
        }
        const dataUrl = await readFileAsDataUrl(file);
        const comma = dataUrl.indexOf(",");
        if (comma < 0) throw new Error(`couldn't read ${file.name}`);
        additions.push({
          id: `${file.name}-${file.lastModified}-${Math.random().toString(36).slice(2)}`,
          name: file.name,
          mimeType: file.type || "image/png",
          dataBase64: dataUrl.slice(comma + 1),
          dataUrl,
        });
      }
      setError(null);
      setComposerImages((current) => [...current, ...additions].slice(0, 4));
    } catch (readError) {
      setError(readError instanceof Error ? readError.message : "couldn't attach that image");
    }
  }

  async function openImageLibrary() {
    setLibraryOpen(true);
    setLibraryLoading(true);
    setLibraryError(null);
    try {
      const response = await fetch("/api/archive");
      const data = await readJson(response);
      if (!response.ok) throw new Error(responseError(data, "couldn't load the local library"));
      const images = Array.isArray(data.generations)
        ? data.generations.flatMap((item) => {
            if (!item || typeof item !== "object") return [];
            const asset = item as Record<string, unknown>;
            if (
              asset.kind !== "image" ||
              typeof asset.id !== "string" ||
              typeof asset.prompt !== "string" ||
              typeof asset.model !== "string" ||
              typeof asset.created_at !== "string"
            ) {
              return [];
            }
            return [{ id: asset.id, kind: "image" as const, prompt: asset.prompt, model: asset.model, created_at: asset.created_at }];
          })
        : [];
      setLibraryImages(images.slice(0, 24));
    } catch (libraryLoadError) {
      setLibraryError(libraryLoadError instanceof Error ? libraryLoadError.message : "couldn't load the local library");
    } finally {
      setLibraryLoading(false);
    }
  }

  async function addLibraryImage(asset: ArchiveImage) {
    try {
      const response = await fetch(`/api/archive/${encodeURIComponent(asset.id)}/file`);
      if (!response.ok) throw new Error("couldn't load that library image");
      const blob = await response.blob();
      const dataUrl = await readFileAsDataUrl(new File([blob], `${asset.id}.png`, { type: blob.type || "image/png" }));
      const comma = dataUrl.indexOf(",");
      if (comma < 0) throw new Error("couldn't read that library image");
      setComposerImages((current) => [
        ...current,
        {
          id: asset.id,
          name: asset.prompt.slice(0, 80) || "library image",
          mimeType: blob.type || "image/png",
          dataBase64: dataUrl.slice(comma + 1),
          dataUrl,
          sourceGenerationId: asset.id,
        },
      ].slice(0, 4));
      setError(null);
      setImageMode("image_edit");
      setLibraryOpen(false);
    } catch (libraryImageError) {
      setLibraryError(libraryImageError instanceof Error ? libraryImageError.message : "couldn't use that image");
    }
  }

  function selectSession(id: string | null) {
    activeSessionRef.current = id;
    setActiveSessionId(id);
  }

  function cancelConversationRequest() {
    conversationRequestIdRef.current += 1;
    conversationAbortRef.current?.abort();
    conversationAbortRef.current = null;
  }

  async function refreshSessions({
    showLoading = false,
    query = sessionSearchRef.current,
    searching = false,
  }: { showLoading?: boolean; query?: string; searching?: boolean } = {}) {
    const requestId = sessionsRequestIdRef.current + 1;
    sessionsRequestIdRef.current = requestId;
    sessionsAbortRef.current?.abort();
    const controller = new AbortController();
    sessionsAbortRef.current = controller;

    if (showLoading) setSessionsLoading(true);
    if (searching) setSessionsSearching(true);
    setSessionsError(null);

    try {
      const normalizedQuery = query.trim().slice(0, 120);
      const url = normalizedQuery
        ? `/api/chat/sessions?q=${encodeURIComponent(normalizedQuery)}`
        : "/api/chat/sessions";
      const res = await fetch(url, { signal: controller.signal });
      const data = await readJson(res);
      if (!res.ok) throw new Error(responseError(data, "couldn't load your chats"));

      const nextSessions = Array.isArray(data.sessions)
        ? data.sessions.map(parseSessionSummary).filter((session): session is ChatSessionSummary => session !== null)
        : [];
      if (
        sessionsRequestIdRef.current !== requestId ||
        normalizedQuery !== sessionSearchRef.current.trim().slice(0, 120)
      ) {
        return null;
      }
      setSessions(sortSessions(nextSessions));
      return nextSessions;
    } catch (err) {
      if (isAbortError(err) || sessionsRequestIdRef.current !== requestId) return null;
      setSessionsError(err instanceof Error ? err.message : "couldn't load your chats");
      return null;
    } finally {
      if (sessionsRequestIdRef.current === requestId) {
        setSessionsLoading(false);
        setSessionsSearching(false);
        sessionsAbortRef.current = null;
      }
    }
  }

  function changeSessionSearch(value: string) {
    const nextQuery = value.slice(0, 120);
    sessionSearchRef.current = nextQuery;
    setSessionSearch(nextQuery);
    setSessionsSearching(true);
    setSessionActionError(null);
    if (sessionSearchTimerRef.current) clearTimeout(sessionSearchTimerRef.current);
    sessionSearchTimerRef.current = setTimeout(() => {
      void refreshSessions({ query: nextQuery, searching: true });
      sessionSearchTimerRef.current = null;
    }, 275);
  }

  async function openSession(
    id: string,
    { force = false, summaryModel = "" }: { force?: boolean; summaryModel?: string } = {},
  ) {
    if (
      !force &&
      (pending || creatingSession || deletingSessionId !== null || modelUpdateInFlightRef.current || branchingMessageIndex !== null)
    )
      return;

    cancelConversationRequest();
    const requestId = conversationRequestIdRef.current;
    const controller = new AbortController();
    conversationAbortRef.current = controller;

    selectSession(id);
    modelOverrideRef.current = false;
    setError(null);
    setModelError(null);
    setSelectedModel(summaryModel || defaultModel);
    setSelectedCharacterId(null);
    setSelectedCharacterName(null);
    setCharacterLocked(false);
    setMessages([]);
    resetImageComposer();
    scrollToStart();
    setConversationLoading(true);

    try {
      const res = await fetch(`/api/chat/sessions/${id}`, { signal: controller.signal });
      const data = await readJson(res);
      if (!res.ok) throw new Error(responseError(data, "couldn't load that chat"));
      if (conversationRequestIdRef.current !== requestId || activeSessionRef.current !== id) return;

      const sessionMessages = Array.isArray(data.messages) ? (data.messages as unknown as SessionMessage[]) : [];
      const detailModel = typeof data.model === "string" && data.model ? data.model : summaryModel || defaultModel;
      const detailWorkflow = isChatWorkflowId(data.workflow) ? data.workflow : "general";
      const detailInternetOverride = typeof data.internet_enabled === "boolean" ? data.internet_enabled : null;
      const detailCharacterId = typeof data.character_id === "string" ? data.character_id : null;
      const detailCharacterName = typeof data.character_name === "string" ? data.character_name : null;
      const detailCharacterLocked = data.character_locked === true;
      autoFollowRef.current = true;
      startTransition(() => {
        setSelectedModel(detailModel);
        setWorkflow(detailWorkflow);
        setInternetOverride(detailInternetOverride);
        setInternetEnabled(detailInternetOverride ?? internetEnabledByDefault);
        setSelectedCharacterId(detailCharacterId);
        setSelectedCharacterName(detailCharacterName);
        setCharacterLocked(detailCharacterLocked);
        setSessions((prev) =>
          prev.map((session) =>
            session.id === id
              ? {
                  ...session,
                  model: detailModel,
                  workflow: detailWorkflow,
                  internet_enabled: detailInternetOverride,
                  character_id: detailCharacterId,
                  character_name: detailCharacterName,
                  character_locked: detailCharacterLocked,
                }
              : session,
          ),
        );
        setMessages(
          sessionMessages.map((message) => ({
            id: nextId(),
            role: message.role === "USER" ? "user" : "assistant",
            text: message.message,
            time: timestamp(message.created_at),
            attachment: parseImageAttachment(message.attachment),
            inputImages: parseInputAttachments(message.attachment),
          })),
        );
      });
    } catch (err) {
      if (isAbortError(err) || conversationRequestIdRef.current !== requestId) return;
      setError(err instanceof Error ? err.message : "couldn't load that chat");
    } finally {
      if (conversationRequestIdRef.current === requestId) {
        setConversationLoading(false);
        conversationAbortRef.current = null;
      }
    }
  }

  useEffect(() => {
    let mounted = true;

    void (async () => {
      const list = await refreshSessions({ showLoading: true });
      if (mounted && list && list.length > 0 && activeSessionRef.current === null) {
        await openSession(list[0].id, { force: true, summaryModel: list[0].model });
      }
    })();

    return () => {
      mounted = false;
      if (sessionSearchTimerRef.current) clearTimeout(sessionSearchTimerRef.current);
      sessionsRequestIdRef.current += 1;
      sessionsAbortRef.current?.abort();
      cancelConversationRequest();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function newSession() {
    if (
      pending ||
      creatingSession ||
      deletingSessionId !== null ||
      modelUpdateInFlightRef.current ||
      branchingMessageIndex !== null ||
      !defaultModel
    )
      return;

    setCreatingSession(true);
    setError(null);
    setModelError(null);
    try {
      const res = await fetch("/api/chat/sessions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          model: defaultModel,
          ...(webDefaultCharacterId ? { characterId: webDefaultCharacterId } : {}),
        }),
      });
      const data = await readJson(res);
      if (!res.ok) throw new Error(responseError(data, "couldn't start a new chat"));
      if (typeof data.session_id !== "string" || !data.session_id) {
        throw new Error("couldn't start a new chat");
      }

      const sessionModel = typeof data.model === "string" && data.model ? data.model : defaultModel;
      cancelConversationRequest();
      selectSession(data.session_id);
      modelOverrideRef.current = false;
      setSelectedModel(sessionModel);
      setWorkflow("general");
      setInternetOverride(null);
      setInternetEnabled(internetEnabledByDefault);
      const sessionCharacterId = typeof data.character_id === "string" ? data.character_id : null;
      const sessionCharacterName = typeof data.character_name === "string" ? data.character_name : null;
      setSelectedCharacterId(sessionCharacterId);
      setSelectedCharacterName(sessionCharacterName);
      setCharacterLocked(data.character_locked === true);
      setMessages([]);
      resetImageComposer();
      scrollToStart();
      setConversationLoading(false);
      setSessionsError(null);
      changeSessionSearch("");
      setSessions((prev) =>
        sortSessions([
          {
            id: data.session_id as string,
            title: "New chat",
            updated_at: new Date().toISOString(),
            model: sessionModel,
            workflow: "general",
            pinned: false,
            internet_enabled: null,
            character_id: sessionCharacterId,
            character_name: sessionCharacterName,
            character_locked: data.character_locked === true,
          },
          ...prev,
        ]),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "couldn't start a new chat");
    } finally {
      setCreatingSession(false);
    }
  }

  async function toggleSessionPin(session: ChatSessionSummary) {
    if (mutatingSessionId) return;

    const nextPinned = !session.pinned;
    setMutatingSessionId(session.id);
    setSessionActionError(null);
    setSessions((current) =>
      sortSessions(current.map((item) => (item.id === session.id ? { ...item, pinned: nextPinned } : item))),
    );

    try {
      const res = await fetch(`/api/chat/sessions/${session.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pinned: nextPinned }),
      });
      const data = await readJson(res);
      if (!res.ok) throw new Error(responseError(data, "couldn't update that conversation"));
      const updated = parseSessionSummary(data);
      if (!updated) throw new Error("the updated conversation was incomplete");
      setSessions((current) =>
        sortSessions(
          current.map((item) =>
            item.id === updated.id ? { ...item, ...updated, snippet: item.snippet } : item,
          ),
        ),
      );
    } catch (err) {
      setSessions((current) =>
        sortSessions(current.map((item) => (item.id === session.id ? { ...item, pinned: session.pinned } : item))),
      );
      setSessionActionError(err instanceof Error ? err.message : "couldn't update that conversation");
    } finally {
      setMutatingSessionId(null);
    }
  }

  async function renameSession(session: ChatSessionSummary, title: string) {
    if (mutatingSessionId) return false;

    setMutatingSessionId(session.id);
    setSessionActionError(null);
    try {
      const res = await fetch(`/api/chat/sessions/${session.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title }),
      });
      const data = await readJson(res);
      if (!res.ok) throw new Error(responseError(data, "couldn't rename that conversation"));
      const updated = parseSessionSummary(data);
      if (!updated) throw new Error("the renamed conversation was incomplete");
      setSessions((current) =>
        sortSessions(
          current.map((item) =>
            item.id === updated.id ? { ...item, ...updated, snippet: item.snippet } : item,
          ),
        ),
      );
      if (sessionSearchRef.current.trim()) {
        void refreshSessions({ query: sessionSearchRef.current, searching: true });
      }
      return true;
    } catch (err) {
      setSessionActionError(err instanceof Error ? err.message : "couldn't rename that conversation");
      return false;
    } finally {
      setMutatingSessionId(null);
    }
  }

  async function removeSession() {
    const session = sessionToDelete;
    if (
      !session ||
      pending ||
      creatingSession ||
      deletingSessionId !== null ||
      branchingMessageIndex !== null ||
      modelUpdateInFlightRef.current
    )
      return;

    setDeletingSessionId(session.id);
    setError(null);
    try {
      const res = await fetch(`/api/chat/sessions/${session.id}`, { method: "DELETE" });
      const data = await readJson(res);
      if (!res.ok) throw new Error(responseError(data, "couldn't delete that chat"));

      setSessions((prev) => prev.filter((item) => item.id !== session.id));
      if (session.id === activeSessionRef.current) {
        cancelConversationRequest();
        selectSession(null);
        setMessages([]);
        resetImageComposer();
        scrollToStart();
        setConversationLoading(false);
        setSelectedModel(defaultModel);
        setModelError(null);
        setSelectedCharacterId(webDefaultCharacterId);
        setSelectedCharacterName(
          characters.find((character) => character.id === webDefaultCharacterId)?.name ?? null,
        );
        setCharacterLocked(false);
      }
      setSessionToDelete(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "couldn't delete that chat");
      setSessionToDelete(null);
    } finally {
      setDeletingSessionId(null);
    }
  }

  async function branchFromMessage(messageIndex?: number) {
    const sourceSessionId = activeSessionRef.current;
    if (
      !sourceSessionId ||
      pending ||
      creatingSession ||
      deletingSessionId !== null ||
      modelUpdateInFlightRef.current ||
      branchingMessageIndex !== null
    )
      return;

    setBranchingMessageIndex(messageIndex ?? -1);
    setError(null);
    try {
      const res = await fetch(`/api/chat/sessions/${sourceSessionId}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(messageIndex === undefined ? {} : { message_index: messageIndex }),
      });
      const data = await readJson(res);
      if (!res.ok) throw new Error(responseError(data, "couldn't branch this chat"));
      if (typeof data.id !== "string" || !data.id) throw new Error("the new branch did not get an id");

      const branch: ChatSessionSummary = {
        id: data.id,
        title: typeof data.title === "string" && data.title ? data.title : "Branched chat",
        updated_at: typeof data.updated_at === "string" ? data.updated_at : new Date().toISOString(),
        model: typeof data.model === "string" && data.model ? data.model : selectedModel,
        workflow: isChatWorkflowId(data.workflow) ? data.workflow : workflow,
        pinned: data.pinned === true,
        internet_enabled: typeof data.internet_enabled === "boolean" ? data.internet_enabled : null,
        character_id: typeof data.character_id === "string" ? data.character_id : null,
        character_name: typeof data.character_name === "string" ? data.character_name : null,
        character_locked: data.character_locked === true,
      };
      changeSessionSearch("");
      setSessions((current) => sortSessions([branch, ...current.filter((session) => session.id !== branch.id)]));
      await openSession(branch.id, { force: true, summaryModel: branch.model });
    } catch (err) {
      setError(err instanceof Error ? err.message : "couldn't branch this chat");
    } finally {
      setBranchingMessageIndex(null);
    }
  }

  async function setChatInternetEnabled(checked: boolean) {
    if (pending || conversationLoading || creatingSession || mutatingSessionId !== null) return;
    const sessionId = activeSessionRef.current;
    const previousEnabled = internetEnabled;
    const previousOverride = internetOverride;
    setInternetEnabled(checked);
    setInternetOverride(checked);
    setError(null);

    if (!sessionId) return;
    setMutatingSessionId(sessionId);
    try {
      const res = await fetch(`/api/chat/sessions/${sessionId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ internetEnabled: checked }),
      });
      const data = await readJson(res);
      if (!res.ok) throw new Error(responseError(data, "couldn't update internet access"));
      setSessions((current) =>
        current.map((session) =>
          session.id === sessionId ? { ...session, internet_enabled: checked } : session,
        ),
      );
    } catch (err) {
      setInternetEnabled(previousEnabled);
      setInternetOverride(previousOverride);
      setError(err instanceof Error ? err.message : "couldn't update internet access");
    } finally {
      setMutatingSessionId(null);
    }
  }

  async function assignCharacter(characterId: string | null) {
    if (
      characterLocked ||
      pending ||
      conversationLoading ||
      creatingSession ||
      characterUpdatePending
    ) return;
    const character = characters.find((item) => item.id === characterId) ?? null;
    const sessionId = activeSessionRef.current;
    setError(null);
    if (!sessionId) {
      setSelectedCharacterId(characterId);
      setSelectedCharacterName(character?.name ?? null);
      return;
    }

    setCharacterUpdatePending(true);
    try {
      const response = await fetch(`/api/chat/sessions/${sessionId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ characterId }),
      });
      const data = await readJson(response);
      if (!response.ok) throw new Error(responseError(data, "couldn’t assign that character"));
      const assignedId = typeof data.character_id === "string" ? data.character_id : null;
      const assignedName = typeof data.character_name === "string" ? data.character_name : null;
      setSelectedCharacterId(assignedId);
      setSelectedCharacterName(assignedName);
      setCharacterLocked(data.character_locked === true);
      setSessions((current) =>
        current.map((session) =>
          session.id === sessionId
            ? {
                ...session,
                character_id: assignedId,
                character_name: assignedName,
                character_locked: data.character_locked === true,
              }
            : session,
        ),
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn’t assign that character");
    } finally {
      setCharacterUpdatePending(false);
    }
  }

  async function importSavedContext() {
    if (characterLocked || pending || characterUpdatePending) return;
    const context = loadChatContext();
    if (!context.persona.trim() && context.memories.length === 0 && context.lore.length === 0) {
      setError("No saved browser Context was found to import.");
      return;
    }
    setCharacterUpdatePending(true);
    setError(null);
    try {
      const sessionId = activeSessionRef.current;
      const response = await fetch("/api/characters/import-context", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          assistant_name: assistantName,
          persona: context.persona,
          memories: context.memories,
          lore: context.lore,
          ...(sessionId ? { active_session_id: sessionId } : {}),
        }),
      });
      const data = await readJson(response);
      if (!response.ok) throw new Error(responseError(data, "couldn’t import saved Context"));
      if (!data.character || typeof data.character !== "object") throw new Error("the imported character was incomplete");
      const imported = data.character as unknown as CharacterInfo;
      setCharacters((current) => [imported, ...current.filter((character) => character.id !== imported.id)]);
      setWebDefaultCharacterId(imported.id);
      if (!sessionId || data.attached === true) {
        setSelectedCharacterId(imported.id);
        setSelectedCharacterName(imported.name);
        if (sessionId) {
          setSessions((current) =>
            current.map((session) =>
              session.id === sessionId
                ? { ...session, character_id: imported.id, character_name: imported.name, character_locked: false }
                : session,
            ),
          );
        }
      } else {
        throw new Error("The saved Context was imported, but this chat already has messages and cannot be changed.");
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn’t import saved Context");
    } finally {
      setCharacterUpdatePending(false);
    }
  }

  async function send(text: string) {
    const trimmed = text.trim();
    const outgoingMode = imageMode;
    const outgoingImages = composerImages;
    const selectedModelInstalled = initialModels.some(
      (model) => model.installed && model.key === selectedModel,
    );
    if (
      !trimmed ||
      !selectedModel ||
      (!modelsError && !selectedModelInstalled) ||
      pending ||
      creatingSession ||
      deletingSessionId !== null ||
      conversationLoading ||
      characterUpdatePending ||
      modelUpdateInFlightRef.current ||
      sendInFlightRef.current
    )
      return;

    // React state updates on the next render. This ref closes the small window
    // where two rapid submit events could both observe pending=false and start
    // competing local model generations.
    sendInFlightRef.current = true;
    setError(null);
    autoFollowRef.current = true;
    setPending(true);
    setActivityStatus(
      selectedCharacterId
        ? `Starting ${selectedCharacterName ?? "character"}…`
        : internetEnabled
          ? "Checking whether tools are needed…"
          : "Thinking…",
    );
    resetStreamingReply();

    try {
      let sessionId = activeSessionRef.current;
      if (!sessionId) {
        const sessionRes = await fetch("/api/chat/sessions", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            ...(workflow === "general" || modelOverrideRef.current ? { model: selectedModel } : {}),
            workflow,
            ...(internetOverride !== null ? { internetEnabled: internetOverride } : {}),
            ...(selectedCharacterId ? { characterId: selectedCharacterId } : {}),
          }),
        });
        const sessionData = await readJson(sessionRes);
        if (!sessionRes.ok) throw new Error(responseError(sessionData, "couldn't start a new chat"));
        if (typeof sessionData.session_id !== "string" || !sessionData.session_id) {
          throw new Error("couldn't start a new chat");
        }

        sessionId = sessionData.session_id;
        const sessionModel =
          typeof sessionData.model === "string" && sessionData.model ? sessionData.model : selectedModel;
        const sessionWorkflow = isChatWorkflowId(sessionData.workflow) ? sessionData.workflow : workflow;
        const sessionInternetOverride =
          typeof sessionData.internet_enabled === "boolean" ? sessionData.internet_enabled : internetOverride;
        const sessionCharacterId =
          typeof sessionData.character_id === "string" ? sessionData.character_id : selectedCharacterId;
        const sessionCharacterName =
          typeof sessionData.character_name === "string"
            ? sessionData.character_name
            : characters.find((character) => character.id === sessionCharacterId)?.name ?? null;
        selectSession(sessionId);
        modelOverrideRef.current = false;
        setSelectedModel(sessionModel);
        setWorkflow(sessionWorkflow);
        setInternetOverride(sessionInternetOverride);
        setInternetEnabled(sessionInternetOverride ?? internetEnabledByDefault);
        setSelectedCharacterId(sessionCharacterId);
        setSelectedCharacterName(sessionCharacterName);
        setCharacterLocked(sessionData.character_locked === true);
        setSessionsError(null);
        changeSessionSearch("");
        setSessions((prev) =>
          sortSessions([
            {
              id: sessionId as string,
              title: "New chat",
              updated_at: new Date().toISOString(),
              model: sessionModel,
              workflow: sessionWorkflow,
              pinned: false,
              internet_enabled: sessionInternetOverride,
              character_id: sessionCharacterId,
              character_name: sessionCharacterName,
              character_locked: sessionData.character_locked === true,
            },
            ...prev,
          ]),
        );
      }

      const userMessage: Message = { id: nextId(), role: "user", text: trimmed, time: timestamp() };
      userMessage.inputImages = outgoingImages.map((image) => ({
        name: image.name,
        mimeType: image.mimeType,
        dataUrl: image.dataUrl,
        ...(image.sourceGenerationId ? { sourceGenerationId: image.sourceGenerationId } : {}),
      }));
      startTransition(() => {
        setMessages((prev) => [...prev, userMessage]);
      });
      setDraft("");
      resetImageComposer();

      const res = await fetch("/api/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: trimmed,
          sessionId,
          ...(visualsEnabled && imageModel && outgoingMode === "auto" && outgoingImages.length === 0
            ? { allowImageGeneration: true, imageModel }
            : {}),
          ...(outgoingMode !== "auto" ? { imageMode: outgoingMode } : {}),
          ...(outgoingImages.length
            ? {
                attachments: outgoingImages.map((image) => ({
                  dataBase64: image.dataBase64,
                  name: image.name,
                  mimeType: image.mimeType,
                  ...(image.sourceGenerationId ? { sourceGenerationId: image.sourceGenerationId } : {}),
                })),
              }
            : {}),
        }),
      });
      if (!res.ok) {
        const errorData = await readJson(res);
        throw new Error(responseError(errorData, "something broke"));
      }
      const data = await readChatStream(res, setActivityStatus, queueReplyToken);
      if (typeof data.reply !== "string") throw new Error("chat returned an empty response");

      if (activeSessionRef.current !== sessionId) return;
      await finishReplyReveal(data.reply);
      const assistantMessage: Message = {
        id: nextId(),
        role: "assistant",
        text: data.reply,
        time: timestamp(),
        attachment:
          data.image && typeof data.image === "object"
            ? parseImageAttachment({ kind: "image", ...(data.image as Record<string, unknown>) })
            : data.video && typeof data.video === "object"
              ? parseImageAttachment({ kind: "video", ...(data.video as Record<string, unknown>) })
            : undefined,
        imageError:
          typeof data.image_error === "string"
            ? data.image_error
            : typeof data.video_error === "string"
              ? data.video_error
              : undefined,
      };
      const responseModel = typeof data.model === "string" && data.model ? data.model : null;
      const responseTitle = typeof data.title === "string" && data.title ? data.title : null;
      const responseCharacterId = typeof data.character_id === "string" ? data.character_id : selectedCharacterId;
      const responseCharacterName =
        typeof data.character_name === "string" ? data.character_name : selectedCharacterName;
      startTransition(() => {
        setMessages((prev) => [...prev, assistantMessage]);
        setStreamingReply("");
        setCharacterLocked(true);
        setSessions((prev) =>
          prev.map((session) =>
            session.id === sessionId ? { ...session, character_locked: true } : session,
          ),
        );

        if (responseModel && !responseCharacterId) {
          setSelectedModel(responseModel);
          setSessions((prev) =>
            prev.map((session) => (session.id === sessionId ? { ...session, model: responseModel } : session)),
          );
        }
        if (responseTitle) {
          setSessions((prev) =>
            sortSessions(prev.map((session) => (session.id === sessionId ? { ...session, title: responseTitle } : session))),
          );
        }
        if (responseCharacterId) {
          setSelectedCharacterId(responseCharacterId);
          setSelectedCharacterName(responseCharacterName);
          setCharacterLocked(true);
          setSessions((prev) =>
            prev.map((session) =>
              session.id === sessionId
                ? {
                    ...session,
                    character_id: responseCharacterId,
                    character_name: responseCharacterName,
                    character_locked: true,
                  }
                : session,
            ),
          );
        }
      });
      void refreshSessions();
    } catch (err) {
      resetStreamingReply();
      setError(err instanceof Error ? err.message : "something broke, try again in a sec");
    } finally {
      sendInFlightRef.current = false;
      setPending(false);
      setActivityStatus(null);
    }
  }

  async function generateCurrentScene() {
    const sessionId = activeSessionRef.current;
    if (
      !sessionId ||
      !visualsEnabled ||
      !imageModel ||
      messages.length === 0 ||
      pending ||
      conversationLoading ||
      creatingSession ||
      deletingSessionId !== null ||
      branchingMessageIndex !== null ||
      sendInFlightRef.current
    ) {
      return;
    }

    sendInFlightRef.current = true;
    setError(null);
    autoFollowRef.current = true;
    setPending(true);
    setActivityStatus("Rendering the current scene locally…");
    resetStreamingReply();
    try {
      const response = await fetch("/api/chat/scene", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sessionId, imageModel }),
      });
      const data = await readJson(response);
      if (!response.ok) {
        throw new Error(responseError(data, "the local image model could not render this scene"));
      }
      const attachment =
        data.image && typeof data.image === "object"
          ? parseImageAttachment({ kind: "image", ...(data.image as Record<string, unknown>) })
          : undefined;
      if (!attachment) throw new Error("the scene finished without an image");
      if (activeSessionRef.current !== sessionId) return;

      const assistantMessage: Message = {
        id: nextId(),
        role: "assistant",
        text: typeof data.reply === "string" ? data.reply : "",
        time: timestamp(),
        attachment,
      };
      startTransition(() => {
        setMessages((current) => [...current, assistantMessage]);
      });
      void refreshSessions();
    } catch (sceneError) {
      setError(sceneError instanceof Error ? sceneError.message : "the local image model could not render this scene");
    } finally {
      sendInFlightRef.current = false;
      setPending(false);
      setActivityStatus(null);
    }
  }

  async function changeSelectedModel(nextModel: string) {
    if (
      !nextModel ||
      nextModel === selectedModel ||
      modelUpdateInFlightRef.current ||
      !initialModels.some((model) => model.installed && model.key === nextModel)
    )
      return;

    const previousModel = selectedModel;
    const sessionId = activeSessionRef.current;
    setModelError(null);
    setSelectedModel(nextModel);

    modelOverrideRef.current = true;
    if (!sessionId) return;

    modelUpdateInFlightRef.current = true;
    setModelUpdatePending(true);
    setSessions((prev) =>
      prev.map((session) => (session.id === sessionId ? { ...session, model: nextModel } : session)),
    );

    try {
      const res = await fetch(`/api/chat/sessions/${sessionId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model: nextModel }),
      });
      const data = await readJson(res);
      if (!res.ok) throw new Error(responseError(data, "the local API rejected that model"));

      const persistedModel = typeof data.model === "string" && data.model ? data.model : nextModel;
      if (activeSessionRef.current === sessionId) setSelectedModel(persistedModel);
      setSessions((prev) =>
        prev.map((session) => (session.id === sessionId ? { ...session, model: persistedModel } : session)),
      );
    } catch (updateError) {
      if (activeSessionRef.current === sessionId) setSelectedModel(previousModel);
      setSessions((prev) =>
        prev.map((session) => (session.id === sessionId ? { ...session, model: previousModel } : session)),
      );
      const reason = updateError instanceof Error ? updateError.message : "the local API could not save it";
      setModelError(`Couldn’t change this chat’s model: ${reason}. The previous model was restored.`);
    } finally {
      modelUpdateInFlightRef.current = false;
      setModelUpdatePending(false);
    }
  }

  const selectedModelInstalled = initialModels.some(
    (model) => model.installed && model.key === selectedModel,
  );
  const defaultModelInstalled = initialModels.some(
    (model) => model.installed && model.key === defaultModel,
  );
  const sessionControlsPending =
    pending || creatingSession || deletingSessionId !== null || modelUpdatePending || characterUpdatePending || branchingMessageIndex !== null;
  const composerUnavailable =
    conversationLoading || creatingSession || deletingSessionId !== null || modelUpdatePending || characterUpdatePending || branchingMessageIndex !== null;
  const modelReady = Boolean(selectedModel) && (modelsError ? activeSessionId !== null : selectedModelInstalled);
  const canCreateDefaultSession = Boolean(defaultModel) && !modelsError && defaultModelInstalled;
  const selectedImageModelInstalled = initialImageModels.some(
    (model) => model.installed && model.key === imageModel,
  );
  const imageComposerActive = imageMode !== "auto" || composerImages.length > 0;
  const imageComposerReady = !imageComposerActive || (
    !imageModelsError && hasInstalledImageModel && selectedImageModelInstalled
  );
  const composerModeLabel =
    imageMode === "image_generate"
      ? "Create image"
      : imageMode === "image_edit"
        ? `Edit ${composerImages.length || 1} image${composerImages.length === 1 ? "" : "s"}`
        : composerImages.length
          ? `${composerImages.length} image${composerImages.length === 1 ? "" : "s"} attached`
          : null;
  const safeAssistantName = (typeof assistantName === "string" ? assistantName.trim() : "") || "Jinx";
  const activeAssistantName = selectedCharacterName || safeAssistantName;
  const selectedCharacter = characters.find((character) => character.id === selectedCharacterId) ?? null;
  const characterPickerLocked =
    characterLocked || pending || conversationLoading || creatingSession || characterUpdatePending;
  const selectedCharacterMissing = Boolean(
    selectedCharacterId && !characters.some((character) => character.id === selectedCharacterId),
  );

  // Rendered inline on mobile (no desktop rail) and portaled into AppRail's
  // chat-route slot on desktop — see the mount call below. Only one of those
  // two placements is ever active at a time, so the ids here never collide.
  const sessionsPanel = (
      <div aria-labelledby="chat-sessions-heading" className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <div className="flex items-center justify-between border-b px-4 py-3">
          <h2 id="chat-sessions-heading" className="font-display text-base font-semibold tracking-[-0.02em]">
            Conversations
          </h2>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={sessionControlsPending || !canCreateDefaultSession}
            onClick={() => void newSession()}
            title={!canCreateDefaultSession ? "Install the saved default chat model in Settings first." : undefined}
          >
            {creatingSession ? "creating…" : "+ new"}
          </Button>
        </div>
        <div className="border-b p-2.5">
          <label htmlFor="conversation-search" className="sr-only">
            Search conversations
          </label>
          <InputGroup>
            <InputGroupAddon>
              <Search className="size-4" />
            </InputGroupAddon>
            <InputGroupInput
              id="conversation-search"
              type="search"
              value={sessionSearch}
              maxLength={120}
              autoComplete="off"
              spellCheck={false}
              aria-busy={sessionsSearching}
              placeholder="Search conversations"
              onChange={(event) => changeSessionSearch(event.target.value)}
              className="h-11 [&::-webkit-search-cancel-button]:appearance-none"
            />
            {(sessionsSearching || sessionSearch) && (
              <InputGroupAddon align="inline-end">
                {sessionsSearching && <Loader2 className="size-3.5 animate-spin text-muted-foreground" />}
                {sessionSearch && (
                  <InputGroupButton
                    size="icon-sm"
                    onClick={() => changeSessionSearch("")}
                    aria-label="Clear conversation search"
                  >
                    <X />
                  </InputGroupButton>
                )}
              </InputGroupAddon>
            )}
          </InputGroup>
          <span className="sr-only" role="status" aria-live="polite">
            {sessionsSearching
              ? "Searching conversations"
              : sessionSearch.trim()
                ? `${sessions.length} conversation${sessions.length === 1 ? "" : "s"} found`
                : ""}
          </span>
          {sessionActionError && (
            <p role="alert" className="mt-2 px-1 text-xs leading-5 text-destructive">
              {sessionActionError}
            </p>
          )}
        </div>
        <div className="min-h-0 flex-1 space-y-1 overflow-y-auto p-2">
          {sessionsLoading && (
            <p role="status" className="px-3 py-4 text-sm text-muted-foreground">
              loading chats…
            </p>
          )}

          {sessionsError && (
            <div className="flex flex-col items-start gap-3 px-3 py-4">
              <p role="alert" className="text-sm text-destructive">
                {sessionsError}
              </p>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={sessionsLoading}
                onClick={() => void refreshSessions({ showLoading: true })}
              >
                try again
              </Button>
            </div>
          )}

          {!sessionsLoading && !sessionsError && !sessionsSearching && sessions.length === 0 && (
            <p className="px-3 py-4 text-sm text-muted-foreground">
              {sessionSearch.trim() ? "No conversations match that search." : "No conversations yet. Start one above."}
            </p>
          )}

          {!sessionsLoading &&
            sessions.map((session) => {
              const active = session.id === activeSessionId;
              const loading = active && conversationLoading;

              return (
                <ChatSessionItem
                  key={session.id}
                  session={session}
                  active={active}
                  loading={loading}
                  disabled={sessionControlsPending}
                  mutating={mutatingSessionId === session.id}
                  onOpen={() => void openSession(session.id, { summaryModel: session.model })}
                  onTogglePin={() => void toggleSessionPin(session)}
                  onRename={(title) => renameSession(session, title)}
                  onDelete={() => setSessionToDelete(session)}
                />
              );
            })}
        </div>
      </div>
  );

  return (
    <div className="chat-workspace mx-auto flex min-h-0 w-full max-w-[96rem] flex-1 flex-col gap-3 px-3 pb-3 pt-0 sm:px-5 sm:pb-4 sm:pt-0">
      <div className="flex min-h-0 flex-1 flex-col gap-3">
        {!isDesktopRail && (
          <aside
            aria-labelledby="chat-sessions-heading"
            className="flex min-h-[12rem] max-h-[30vh] min-w-0 flex-col overflow-hidden rounded-xl border bg-card text-card-foreground md:hidden"
          >
            {sessionsPanel}
          </aside>
        )}
        <div className="chat-panel relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        <div
          ref={listRef}
          onWheelCapture={(event) => {
            if (event.deltaY < 0) autoFollowRef.current = false;
          }}
          onTouchMoveCapture={() => {
            autoFollowRef.current = false;
          }}
          role="log"
          aria-label="Conversation"
          aria-live="polite"
          aria-busy={conversationLoading || pending}
          className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6 sm:py-6"
        >
          <div className="mx-auto w-full max-w-[56rem] space-y-5">
          {sessionsLoading && !activeSessionId && (
            <p role="status" className="flex h-full items-center justify-center text-sm text-muted-foreground">
              loading chats…
            </p>
          )}

          {conversationLoading && (
            <p role="status" className="flex h-full items-center justify-center text-sm text-muted-foreground">
              loading conversation…
            </p>
          )}

          {messages.length === 0 && !pending && !sessionsLoading && !conversationLoading && !sessionsError && !error && (
            <div className="flex min-h-full flex-col items-center justify-center gap-5 px-6 py-10 text-center">
              {selectedCharacterId ? (
                <CharacterAvatar
                  characterId={selectedCharacterId}
                  name={activeAssistantName}
                  updatedAt={selectedCharacter?.avatar_updated_at}
                  className="size-16"
                  onView={() => openAvatarView(selectedCharacterId, activeAssistantName, selectedCharacter?.avatar_updated_at)}
                />
              ) : (
                <span className="grid h-16 w-16 place-items-center rounded-3xl bg-primary text-primary-foreground shadow-[0_10px_30px_oklch(0%_0_0_/_0.12)]">
                  <Logomark size={29} />
                </span>
              )}
              <h3 className="font-display text-2xl font-semibold tracking-[-0.045em] sm:text-3xl">What’s on your mind?</h3>
            </div>
          )}

          {messages.map((m, index) => (
            <ViewTransition key={m.id} enter="fade-in" default="none">
              <div className={m.role === "user" ? "group flex justify-end" : "group flex items-start gap-3"}>
                {m.role === "assistant" && (
                  selectedCharacterId ? (
                    <CharacterAvatar
                      characterId={selectedCharacterId}
                      name={activeAssistantName}
                      updatedAt={selectedCharacter?.avatar_updated_at}
                      className="mt-0.5 size-12"
                      onView={() => openAvatarView(selectedCharacterId, activeAssistantName, selectedCharacter?.avatar_updated_at)}
                    />
                  ) : (
                    <span className="mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-lg border bg-muted text-foreground">
                      <Logomark size={15} />
                    </span>
                  )
                )}
                <div className="max-w-[42rem] space-y-1.5">
                  <span className="block font-mono text-xs text-muted-foreground">
                    {m.role === "user" ? userName : activeAssistantName} · {m.time}
                  </span>
                  {m.text && (
                    <div
                      className={cn(
                        "text-[15px] leading-relaxed text-pretty break-words",
                        m.role === "user"
                          ? "rounded-2xl rounded-tr-sm bg-muted px-4 py-3 text-foreground"
                          : "font-reply",
                      )}
                    >
                      <MarkdownMessage>{m.text}</MarkdownMessage>
                    </div>
                  )}
                  {m.inputImages && m.inputImages.length > 0 && (
                    <div className="flex flex-wrap gap-2">
                      {m.inputImages.map((image, imageIndex) => (
                        <div
                          key={`${image.name}-${imageIndex}`}
                          className="flex items-center gap-2 rounded-lg border bg-muted/50 p-1.5 pr-2.5"
                        >
                          {image.dataUrl ? (
                            // eslint-disable-next-line @next/next/no-img-element -- local attachment preview
                            <img src={image.dataUrl} alt="" className="size-12 rounded-md object-cover" />
                          ) : (
                            <span className="grid size-12 place-items-center rounded-md bg-background text-muted-foreground">
                              <FileImage className="size-4" />
                            </span>
                          )}
                          <span className="max-w-40 truncate text-xs text-muted-foreground">{image.name}</span>
                        </div>
                      ))}
                    </div>
                  )}
                  {m.attachment && (
                    <Artifact
                      kind={m.attachment.kind}
                      src={
                        m.attachment.image_base64
                          ? `data:image/png;base64,${m.attachment.image_base64}`
                          : `/api/archive/${encodeURIComponent(m.attachment.generation_id)}/file`
                      }
                      alt={m.attachment.prompt}
                      model={m.attachment.model}
                      time={m.time}
                      prompt={m.attachment.prompt}
                      generationId={m.attachment.generation_id}
                    />
                  )}
                  {m.attachment?.reference_message && (
                    <p className="text-xs leading-relaxed text-muted-foreground">{m.attachment.reference_message}</p>
                  )}
                  {m.imageError && <p className="text-xs leading-relaxed text-destructive">{m.imageError}</p>}
                  <div className="flex min-h-5 items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100">
                    <button
                      type="button"
                      disabled={sessionControlsPending || !activeSessionId}
                      onClick={() => void branchFromMessage(index)}
                      className="rounded px-1.5 py-1 font-mono text-xs text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-40"
                    >
                      {branchingMessageIndex === index ? "branching..." : "branch here"}
                    </button>
                  </div>
                </div>
              </div>
            </ViewTransition>
          ))}

          {pending && (
            <div className="flex items-start gap-3">
              {selectedCharacterId ? (
                <CharacterAvatar
                  characterId={selectedCharacterId}
                  name={activeAssistantName}
                  updatedAt={selectedCharacter?.avatar_updated_at}
                  className="size-12"
                  onView={() => openAvatarView(selectedCharacterId, activeAssistantName, selectedCharacter?.avatar_updated_at)}
                />
              ) : (
                <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg border bg-muted text-foreground">
                  <Logomark size={15} />
                </span>
              )}
              <div className="max-w-[42rem] space-y-1.5">
                <span className="block font-mono text-xs text-muted-foreground">{activeAssistantName}</span>
                {streamingReply ? (
                  <div className="text-[15px] leading-relaxed text-pretty break-words font-reply">
                    <MarkdownMessage>{streamingReply}</MarkdownMessage>
                    <span aria-hidden className="ml-0.5 inline-block h-4 w-0.5 animate-pulse bg-muted-foreground align-[-0.1em]" />
                    {activityStatus && (
                      <span role="status" className="mt-2 flex items-center gap-2 text-xs text-muted-foreground">
                        <Loader2 aria-hidden className="size-3.5 shrink-0 animate-spin" />
                        {activityStatus}
                      </span>
                    )}
                  </div>
                ) : (
                  <p
                    role="status"
                    aria-live="polite"
                    className="flex items-center gap-2 text-[15px] text-muted-foreground font-reply"
                  >
                    <Loader2 aria-hidden className="size-4 shrink-0 animate-spin" />
                    <span>{activityStatus ?? `${activeAssistantName} is thinking…`}</span>
                  </p>
                )}
              </div>
            </div>
          )}
          </div>
        </div>

        {error && (
          <p role="alert" className="border-t px-5 py-2.5 text-sm text-destructive">
            {error}
          </p>
        )}

        <div className="mx-auto w-full max-w-[56rem] px-4 pb-2.5 sm:px-6 sm:pb-4">
        <form
          name="chat-composer"
          aria-label="Send a message"
          className="chat-composer flex min-w-0 flex-col gap-1.5 rounded-2xl border bg-muted p-2.5 sm:p-3"
          onSubmit={(e) => {
            e.preventDefault();
            void send(draft);
          }}
        >
          <input
            ref={fileInputRef}
            type="file"
            accept="image/*"
            multiple
            className="sr-only"
            onChange={(event) => {
              if (event.target.files) void addFiles(event.target.files);
              event.currentTarget.value = "";
            }}
          />
          {(composerImages.length > 0 || composerModeLabel || selectedCharacterId) && (
            <div className="flex min-w-0 flex-wrap items-center gap-2 px-1 pt-0.5">
              {selectedCharacterId && (
                <Badge variant="secondary" className="h-7 gap-1.5 rounded-md px-2.5">
                  <CharacterAvatar
                    characterId={selectedCharacterId}
                    name={activeAssistantName}
                    updatedAt={selectedCharacter?.avatar_updated_at}
                    className="size-5"
                  />
                  {selectedCharacterName ?? "Archived character"}
                  {characterLocked && <span className="font-mono text-[10px] text-muted-foreground">locked</span>}
                </Badge>
              )}
              {composerImages.map((image) => (
                <div key={image.id} className="group relative flex items-center gap-2 rounded-lg border bg-background/60 p-1.5 pr-7">
                  {/* eslint-disable-next-line @next/next/no-img-element -- local FileReader preview */}
                  <img src={image.dataUrl} alt="" className="size-9 rounded-md object-cover" />
                  <span className="max-w-36 truncate text-xs text-muted-foreground">{image.name}</span>
                  <button
                    type="button"
                    aria-label={`Remove ${image.name}`}
                    onClick={() => removeComposerImage(image.id)}
                    className="absolute right-1 top-1 grid size-5 place-items-center rounded-full text-muted-foreground hover:bg-muted hover:text-foreground"
                  >
                    <X className="size-3" />
                  </button>
                </div>
              ))}
              {composerModeLabel && (
                <Badge variant="secondary" className="h-7 gap-1.5 rounded-md px-2.5">
                  {imageMode === "image_edit" ? <WandSparkles className="size-3.5" /> : <ImagePlus className="size-3.5" />}
                  {composerModeLabel}
                  <button
                    type="button"
                    aria-label="Clear image mode"
                    onClick={resetImageComposer}
                    className="ml-0.5 rounded-full p-0.5 hover:bg-foreground/10"
                  >
                    <X className="size-3" />
                  </button>
                </Badge>
              )}
            </div>
          )}
          <label htmlFor="chat-input" className="sr-only">
            Message
          </label>
          <Textarea
            id="chat-input"
            name="message"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void send(draft);
              }
            }}
            rows={1}
            placeholder="Message Jinx…"
            autoComplete="off"
            className="chat-composer__input min-h-14 max-h-40 w-full min-w-0 resize-y rounded-xl border-transparent bg-transparent px-3 py-2.5 text-[15px] leading-6 shadow-none focus-visible:border-transparent focus-visible:ring-0 focus-visible:outline-2 focus-visible:outline-primary focus-visible:outline-offset-2"
          />
          <div className="flex min-w-0 items-center justify-between gap-2 px-1 pb-0.5">
            <div className="flex min-w-0 items-center gap-1.5">
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button type="button" variant="ghost" size="icon" aria-label="Add chat tools" title="Add chat tools" className="shrink-0 rounded-lg text-muted-foreground">
                    <Plus />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent side="top" align="start" className="w-64">
                  <DropdownMenuLabel>Local actions</DropdownMenuLabel>
                  <DropdownMenuItem onSelect={() => fileInputRef.current?.click()}>
                    <Paperclip />
                    <span>Add photos &amp; files</span>
                    <DropdownMenuShortcut>local</DropdownMenuShortcut>
                  </DropdownMenuItem>
                  <DropdownMenuItem onSelect={() => void openImageLibrary()}>
                    <Library />
                    <span>Add from library</span>
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    disabled={!hasInstalledImageModel || Boolean(imageModelsError)}
                    onSelect={() => setImageMode(composerImages.length ? "image_edit" : "image_generate")}
                    title={imageModelsError ?? undefined}
                  >
                    <ImagePlus />
                    <span>Create image</span>
                  </DropdownMenuItem>
                  {composerImages.length > 0 && (
                    <DropdownMenuItem
                      disabled={!hasInstalledImageModel || Boolean(imageModelsError)}
                      onSelect={() => setImageMode("image_edit")}
                    >
                      <WandSparkles />
                      <span>Edit attached image</span>
                    </DropdownMenuItem>
                  )}
                  <DropdownMenuSeparator />
                  <DropdownMenuLabel>Chat tools</DropdownMenuLabel>
                  <DropdownMenuSub>
                    <DropdownMenuSubTrigger title={characterLocked ? "Characters are locked after the first message." : undefined}>
                      <Bot />
                      <span>Character</span>
                      {selectedCharacterName && <DropdownMenuShortcut>{selectedCharacterName}</DropdownMenuShortcut>}
                    </DropdownMenuSubTrigger>
                    <DropdownMenuSubContent className="w-64">
                      <DropdownMenuLabel>{characterLocked ? "Locked for this chat" : "Choose before the first message"}</DropdownMenuLabel>
                      <DropdownMenuRadioGroup
                        value={selectedCharacterId ?? "__none__"}
                        onValueChange={(value) => void assignCharacter(value === "__none__" ? null : value)}
                      >
                        <DropdownMenuRadioItem value="__none__" disabled={characterPickerLocked}>No character</DropdownMenuRadioItem>
                        {characters.map((character) => (
                          <DropdownMenuRadioItem key={character.id} value={character.id} disabled={characterPickerLocked}>
                            <CharacterAvatar
                              characterId={character.id}
                              name={character.name}
                              updatedAt={character.avatar_updated_at}
                              className="size-5"
                            />
                            {character.name}
                          </DropdownMenuRadioItem>
                        ))}
                        {selectedCharacterMissing && selectedCharacterId && (
                          <DropdownMenuRadioItem value={selectedCharacterId} disabled>
                            {selectedCharacterName ?? "Archived character"}
                          </DropdownMenuRadioItem>
                        )}
                      </DropdownMenuRadioGroup>
                      <DropdownMenuSeparator />
                      <DropdownMenuItem disabled={characterPickerLocked} onSelect={() => void importSavedContext()}>
                        <Upload /> Import saved Context
                      </DropdownMenuItem>
                      <DropdownMenuItem asChild>
                        <a href="/settings?section=characters"><Bot /> Manage characters</a>
                      </DropdownMenuItem>
                    </DropdownMenuSubContent>
                  </DropdownMenuSub>
                  <DropdownMenuSeparator />
                  <DropdownMenuCheckboxItem
                    checked={internetEnabled}
                    disabled={pending || conversationLoading || creatingSession || mutatingSessionId !== null}
                    onCheckedChange={(checked) => void setChatInternetEnabled(checked === true)}
                    title="Allow this chat to search the web, read pages, and use enabled MCP servers. Inference stays local."
                  >
                    <Globe2 />
                    <span>Internet access</span>
                    <DropdownMenuShortcut>{internetOverride === null ? "global" : "this chat"}</DropdownMenuShortcut>
                  </DropdownMenuCheckboxItem>
                  <DropdownMenuCheckboxItem
                    checked={visualsEnabled}
                    disabled={
                      !hasInstalledImageModel ||
                      Boolean(imageModelsError) ||
                      pending ||
                      conversationLoading ||
                      creatingSession ||
                      deletingSessionId !== null ||
                      branchingMessageIndex !== null
                    }
                    onCheckedChange={(checked) => setVisualsEnabled(checked === true)}
                    title={
                      imageModelsError
                        ? imageModelsError
                        : hasInstalledImageModel
                          ? "Let Jinx render a scene from the current roleplay when it helps."
                          : "Install an image model in Settings to enable visuals."
                    }
                  >
                    <ImageIcon />
                    <span>Roleplay visuals</span>
                  </DropdownMenuCheckboxItem>
                </DropdownMenuContent>
              </DropdownMenu>
              {(visualsEnabled || imageComposerActive) && (
                <div className="min-w-0 max-w-[11rem]">
                  <ModelPicker
                    kind="image"
                    models={initialImageModels}
                    selectedKey={imageModel}
                    onSelectionChange={setImageModel}
                    loadError={imageModelsError}
                    compact
                  />
                </div>
              )}
              {visualsEnabled && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="shrink-0"
                  disabled={
                    !activeSessionId ||
                    messages.length === 0 ||
                    pending ||
                    conversationLoading ||
                    creatingSession ||
                    deletingSessionId !== null ||
                    branchingMessageIndex !== null ||
                    Boolean(imageModelsError) ||
                    !selectedImageModelInstalled
                  }
                  onClick={() => void generateCurrentScene()}
                  title={
                    !activeSessionId || messages.length === 0
                      ? "Start the roleplay before generating its current scene."
                      : "Generate an image from the current conversation without sending a prompt."
                  }
                >
                  <WandSparkles />
                  <span className="hidden sm:inline">Generate scene</span>
                  <span className="sr-only sm:hidden">Generate scene</span>
                </Button>
              )}
            </div>
            <div className="flex min-w-0 items-center gap-1.5">
              <div className="min-w-0 max-w-[13rem]">
                <ChatModelPicker
                  models={initialModels}
                  selectedKey={selectedModel}
                  onSelectionChange={(model) => void changeSelectedModel(model)}
                  helperText={
                    activeSessionId
                      ? "Saved with this conversation."
                      : "Used when the first message creates this conversation."
                  }
                  loadError={modelsError}
                  selectionError={modelError}
                  updating={modelUpdatePending}
                  compact
                  disabled={pending || conversationLoading || creatingSession || deletingSessionId !== null || branchingMessageIndex !== null}
                />
              </div>
              <Button
                type="submit"
                size="icon"
                aria-label={pending ? "sending" : "send"}
                disabled={pending || composerUnavailable || !draft.trim() || !modelReady || !imageComposerReady}
                className="chat-composer__send h-9 w-9 shrink-0 rounded-full"
              >
                <ArrowUp />
                <span className="sr-only">{pending ? "sending…" : "send"}</span>
              </Button>
            </div>
          </div>
        </form>
        </div>

        </div>

      </div>

      {isDesktopRail && railSlot ? createPortal(sessionsPanel, railSlot) : null}

      <Dialog open={viewedAvatar !== null} onOpenChange={(open) => !open && setViewedAvatar(null)}>
        <DialogContent className="max-w-sm">
          <DialogHeader>
            <DialogTitle>{viewedAvatar?.name ?? "Profile picture"}</DialogTitle>
            <DialogDescription className="sr-only">Full-size profile picture.</DialogDescription>
          </DialogHeader>
          {viewedAvatar && (
            // eslint-disable-next-line @next/next/no-img-element -- full-size local avatar preview
            <img
              src={characterAvatarUrl(viewedAvatar.characterId, viewedAvatar.updatedAt)}
              alt={`${viewedAvatar.name} profile picture`}
              className="aspect-square w-full rounded-lg object-cover"
            />
          )}
        </DialogContent>
      </Dialog>

      <Dialog open={libraryOpen} onOpenChange={setLibraryOpen}>
        <DialogContent className="max-h-[min(38rem,calc(100dvh-3rem))] max-w-2xl overflow-y-auto">
          <DialogHeader>
            <DialogTitle>Add from library</DialogTitle>
            <DialogDescription>Choose a local image from Jinx Archive to attach for an edit.</DialogDescription>
          </DialogHeader>
          {libraryLoading && (
            <p role="status" className="flex items-center gap-2 py-8 text-sm text-muted-foreground">
              <Loader2 className="size-4 animate-spin" /> Loading local images…
            </p>
          )}
          {libraryError && <p role="alert" className="text-sm text-destructive">{libraryError}</p>}
          {!libraryLoading && !libraryError && libraryImages.length === 0 && (
            <div className="flex flex-col items-center gap-2 py-10 text-center text-sm text-muted-foreground">
              <FileImage className="size-6" />
              <p>Your Archive has no generated images yet.</p>
            </div>
          )}
          {!libraryLoading && !libraryError && libraryImages.length > 0 && (
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {libraryImages.map((asset) => (
                <button
                  key={asset.id}
                  type="button"
                  onClick={() => void addLibraryImage(asset)}
                  className="group overflow-hidden rounded-lg border text-left outline-none transition-colors hover:border-foreground/40 focus-visible:ring-2 focus-visible:ring-ring"
                >
                  {/* eslint-disable-next-line @next/next/no-img-element -- archive file endpoint */}
                  <img
                    src={`/api/archive/${encodeURIComponent(asset.id)}/file`}
                    alt={asset.prompt}
                    className="aspect-square w-full object-cover transition-opacity group-hover:opacity-80"
                    loading="lazy"
                  />
                  <span className="block truncate px-2 py-1.5 text-xs text-muted-foreground">{asset.prompt}</span>
                </button>
              ))}
            </div>
          )}
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={sessionToDelete !== null}
        title="delete this chat?"
        description={
          sessionToDelete
            ? `This permanently deletes “${sessionToDelete.title}” and every message in it. This can't be undone.`
            : "This permanently deletes the chat and every message in it. This can't be undone."
        }
        confirmLabel="delete chat"
        pending={deletingSessionId !== null}
        onConfirm={removeSession}
        onClose={() => {
          if (deletingSessionId === null) setSessionToDelete(null);
        }}
      />
    </div>
  );
}
