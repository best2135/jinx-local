"use client";

import { startTransition, useEffect, useMemo, useRef, useState, ViewTransition } from "react";

import { ChatModelPicker } from "@/components/ChatModelPicker";
import { ChatSessionItem, type ChatSessionSummary } from "@/components/ChatSessionItem";
import { CharacterContextPanel, type ContextTab, type LoreEntry } from "@/components/CharacterContextPanel";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { ModelPicker } from "@/components/ModelPicker";
import { Logomark } from "@/components/Logomark";
import { MarkdownMessage } from "@/components/MarkdownMessage";
import type { ChatAttachment, ModelInfo } from "@/lib/api";

type InlineImageAttachment = ChatAttachment & { image_base64?: string };

interface Message {
  id: string;
  role: "user" | "assistant";
  text: string;
  time: string;
  attachment?: InlineImageAttachment;
  imageError?: string;
}

interface SessionMessage {
  role: string;
  message: string;
  created_at: string;
  attachment?: unknown;
}

const SUGGESTIONS = [
  "give me a blunt read on this idea",
  "turn this into a sharper plan",
  "stay with me while i untangle this",
];

const CONTEXT_STORAGE_KEY = "jinx.chat-context.v1";
const VISUALS_STORAGE_KEY = "jinx.chat-visuals.v1";

interface StoredContext {
  persona?: unknown;
  memories?: unknown;
  lore?: unknown;
}

function timestamp(iso?: string) {
  return new Date(iso ?? Date.now()).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

async function readJson(response: Response): Promise<Record<string, unknown>> {
  return response.json().catch(() => ({})) as Promise<Record<string, unknown>>;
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
    candidate.kind !== "image" ||
    typeof candidate.generation_id !== "string" ||
    !candidate.generation_id ||
    typeof candidate.prompt !== "string" ||
    typeof candidate.model !== "string"
  ) {
    return undefined;
  }
  return {
    kind: "image",
    generation_id: candidate.generation_id,
    prompt: candidate.prompt,
    model: candidate.model,
    ...(typeof candidate.image_base64 === "string" && candidate.image_base64
      ? { image_base64: candidate.image_base64 }
      : {}),
  };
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
    pinned: candidate.pinned === true,
    snippet: typeof candidate.snippet === "string" && candidate.snippet ? candidate.snippet : null,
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
  assistantTagline: string;
  initialModels: ModelInfo[];
  defaultModel: string;
  modelsError: string | null;
  initialImageModels: ModelInfo[];
  defaultImageModel: string;
  imageModelsError: string | null;
}

export function ChatClient({
  userName,
  assistantName,
  assistantTagline,
  initialModels,
  defaultModel,
  modelsError,
  initialImageModels,
  defaultImageModel,
  imageModelsError,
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
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [backend, setBackend] = useState<string | null>(null);
  const [selectedModel, setSelectedModel] = useState(defaultModel);
  const [imageModel, setImageModel] = useState(defaultImageModel);
  const [visualsEnabled, setVisualsEnabled] = useState(false);
  const [visualsHydrated, setVisualsHydrated] = useState(false);
  const [modelUpdatePending, setModelUpdatePending] = useState(false);
  const [modelError, setModelError] = useState<string | null>(null);
  const [contextOpen, setContextOpen] = useState(false);
  const [contextTab, setContextTab] = useState<ContextTab>("overview");
  const [persona, setPersona] = useState("");
  const [memories, setMemories] = useState<string[]>([]);
  const [lore, setLore] = useState<LoreEntry[]>([]);
  const [contextHydrated, setContextHydrated] = useState(false);
  const [branchingMessageIndex, setBranchingMessageIndex] = useState<number | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const idRef = useRef(0);
  const activeSessionRef = useRef<string | null>(null);
  const conversationRequestIdRef = useRef(0);
  const conversationAbortRef = useRef<AbortController | null>(null);
  const sessionsRequestIdRef = useRef(0);
  const sessionsAbortRef = useRef<AbortController | null>(null);
  const sessionSearchTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const sessionSearchRef = useRef("");
  const modelUpdateInFlightRef = useRef(false);

  const hasInstalledImageModel = initialImageModels.some((model) => model.installed);

  const contextPrompt = useMemo(() => {
    const sections = [
      persona.trim() ? `Persona\n${persona.trim()}` : "",
      memories.length ? `Pinned memory\n${memories.map((memory) => `- ${memory}`).join("\n")}` : "",
      lore.length
        ? `Lorebook\n${lore
            .map((entry) => `- ${entry.title}${entry.keywords ? ` [${entry.keywords}]` : ""}: ${entry.content}`)
            .join("\n")}`
        : "",
    ].filter(Boolean);
    return sections.join("\n\n").slice(0, 8000);
  }, [lore, memories, persona]);

  const contextCount = (persona.trim() ? 1 : 0) + memories.length + lore.length;

  useEffect(() => {
    let cancelled = false;
    let nextPersona = "";
    let nextMemories: string[] = [];
    let nextLore: LoreEntry[] = [];
    try {
      const stored = window.localStorage.getItem(CONTEXT_STORAGE_KEY);
      if (stored) {
        const parsed = JSON.parse(stored) as StoredContext;
        if (typeof parsed.persona === "string") nextPersona = parsed.persona.slice(0, 1600);
        if (Array.isArray(parsed.memories)) {
          nextMemories = parsed.memories
            .filter((value): value is string => typeof value === "string")
            .map((value) => value.slice(0, 280))
            .slice(0, 24);
        }
        if (Array.isArray(parsed.lore)) {
          nextLore = parsed.lore
            .filter(
              (entry): entry is LoreEntry =>
                Boolean(entry) &&
                typeof entry === "object" &&
                typeof (entry as LoreEntry).id === "string" &&
                typeof (entry as LoreEntry).title === "string" &&
                typeof (entry as LoreEntry).keywords === "string" &&
                typeof (entry as LoreEntry).content === "string",
            )
            .map((entry) => ({
              id: entry.id,
              title: entry.title.slice(0, 80),
              keywords: entry.keywords.slice(0, 120),
              content: entry.content.slice(0, 800),
            }))
            .slice(0, 24);
        }
      }
    } catch {
      // A malformed local context should never block the chat workspace.
    }

    queueMicrotask(() => {
      if (cancelled) return;
      setPersona(nextPersona);
      setMemories(nextMemories);
      setLore(nextLore);
      setContextHydrated(true);
    });

    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!contextHydrated) return;
    try {
      window.localStorage.setItem(CONTEXT_STORAGE_KEY, JSON.stringify({ persona, memories, lore }));
    } catch {
      // Local persistence is a convenience; a full storage bucket must not break chat.
    }
  }, [contextHydrated, lore, memories, persona]);

  useEffect(() => {
    let cancelled = false;
    let enabled = hasInstalledImageModel;
    try {
      const stored = window.localStorage.getItem(VISUALS_STORAGE_KEY);
      if (stored === "1" || stored === "0") enabled = stored === "1";
    } catch {
      // Visual preferences are optional; default to the capability the server exposed.
    }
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
    try {
      window.localStorage.setItem(VISUALS_STORAGE_KEY, visualsEnabled ? "1" : "0");
    } catch {
      // Local persistence is a convenience; blocked storage must not break chat.
    }
  }, [visualsEnabled, visualsHydrated]);

  function nextId() {
    idRef.current += 1;
    return `m${idRef.current}`;
  }

  function contextId(prefix: string) {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      return `${prefix}-${crypto.randomUUID()}`;
    }
    return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
  }

  function addMemory(value: string) {
    const trimmed = value.trim().slice(0, 280);
    if (!trimmed) return;
    setMemories((current) => {
      if (current.some((memory) => memory.toLowerCase() === trimmed.toLowerCase())) return current;
      return [...current, trimmed].slice(-24);
    });
  }

  function addLore(entry: Omit<LoreEntry, "id">) {
    const title = entry.title.trim().slice(0, 80);
    const content = entry.content.trim().slice(0, 800);
    if (!title || !content) return;
    setLore((current) =>
      [
        ...current,
        {
          id: contextId("lore"),
          title,
          keywords: entry.keywords.trim().slice(0, 120),
          content,
        },
      ].slice(-24),
    );
  }

  function openContext(tab: ContextTab = "overview") {
    setContextTab(tab);
    setContextOpen(true);
  }

  function scrollToEnd() {
    requestAnimationFrame(() => {
      const list = listRef.current;
      if (!list) return;
      const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      list.scrollTo({ top: list.scrollHeight, behavior: reduceMotion ? "auto" : "smooth" });
    });
  }

  function scrollToStart() {
    requestAnimationFrame(() => {
      listRef.current?.scrollTo({ top: 0, behavior: "auto" });
    });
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
    setError(null);
    setModelError(null);
    setSelectedModel(summaryModel || defaultModel);
    setBackend(null);
    setMessages([]);
    scrollToStart();
    setConversationLoading(true);

    try {
      const res = await fetch(`/api/chat/sessions/${id}`, { signal: controller.signal });
      const data = await readJson(res);
      if (!res.ok) throw new Error(responseError(data, "couldn't load that chat"));
      if (conversationRequestIdRef.current !== requestId || activeSessionRef.current !== id) return;

      const sessionMessages = Array.isArray(data.messages) ? (data.messages as unknown as SessionMessage[]) : [];
      const detailModel = typeof data.model === "string" && data.model ? data.model : summaryModel || defaultModel;
      startTransition(() => {
        setSelectedModel(detailModel);
        setSessions((prev) =>
          prev.map((session) => (session.id === id ? { ...session, model: detailModel } : session)),
        );
        setMessages(
          sessionMessages.map((message) => ({
            id: nextId(),
            role: message.role === "USER" ? "user" : "assistant",
            text: message.message,
            time: timestamp(message.created_at),
            attachment: parseImageAttachment(message.attachment),
          })),
        );
      });
      if (sessionMessages.length > 0) scrollToEnd();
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
        body: JSON.stringify({ model: defaultModel }),
      });
      const data = await readJson(res);
      if (!res.ok) throw new Error(responseError(data, "couldn't start a new chat"));
      if (typeof data.session_id !== "string" || !data.session_id) {
        throw new Error("couldn't start a new chat");
      }

      const sessionModel = typeof data.model === "string" && data.model ? data.model : defaultModel;
      cancelConversationRequest();
      selectSession(data.session_id);
      setSelectedModel(sessionModel);
      setMessages([]);
      scrollToStart();
      setConversationLoading(false);
      setBackend(null);
      setSessionsError(null);
      changeSessionSearch("");
      setSessions((prev) =>
        sortSessions([
          {
            id: data.session_id as string,
            title: "New chat",
            updated_at: new Date().toISOString(),
            model: sessionModel,
            pinned: false,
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
        scrollToStart();
        setConversationLoading(false);
        setBackend(null);
        setSelectedModel(defaultModel);
        setModelError(null);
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
        pinned: data.pinned === true,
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

  async function send(text: string) {
    const trimmed = text.trim();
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
      modelUpdateInFlightRef.current
    )
      return;

    setError(null);
    setPending(true);

    try {
      let sessionId = activeSessionRef.current;
      if (!sessionId) {
        const sessionRes = await fetch("/api/chat/sessions", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ model: selectedModel }),
        });
        const sessionData = await readJson(sessionRes);
        if (!sessionRes.ok) throw new Error(responseError(sessionData, "couldn't start a new chat"));
        if (typeof sessionData.session_id !== "string" || !sessionData.session_id) {
          throw new Error("couldn't start a new chat");
        }

        sessionId = sessionData.session_id;
        const sessionModel =
          typeof sessionData.model === "string" && sessionData.model ? sessionData.model : selectedModel;
        selectSession(sessionId);
        setSelectedModel(sessionModel);
        setSessionsError(null);
        changeSessionSearch("");
        setSessions((prev) =>
          sortSessions([
            {
              id: sessionId as string,
              title: "New chat",
              updated_at: new Date().toISOString(),
              model: sessionModel,
              pinned: false,
            },
            ...prev,
          ]),
        );
      }

      const userMessage: Message = { id: nextId(), role: "user", text: trimmed, time: timestamp() };
      startTransition(() => {
        setMessages((prev) => [...prev, userMessage]);
      });
      setDraft("");
      scrollToEnd();

      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: trimmed,
          sessionId,
          ...(contextPrompt ? { context: contextPrompt } : {}),
          ...(visualsEnabled && imageModel
            ? { allowImageGeneration: true, imageModel }
            : {}),
        }),
      });
      const data = await readJson(res);
      if (!res.ok) throw new Error(responseError(data, "something broke"));
      if (typeof data.reply !== "string") throw new Error("chat returned an empty response");

      if (activeSessionRef.current !== sessionId) return;
      const assistantMessage: Message = {
        id: nextId(),
        role: "assistant",
        text: data.reply,
        time: timestamp(),
        attachment:
          data.image && typeof data.image === "object"
            ? parseImageAttachment({ kind: "image", ...(data.image as Record<string, unknown>) })
            : undefined,
        imageError: typeof data.image_error === "string" ? data.image_error : undefined,
      };
      const responseModel = typeof data.model === "string" && data.model ? data.model : null;
      startTransition(() => {
        setMessages((prev) => [...prev, assistantMessage]);
        setBackend(typeof data.backend === "string" ? data.backend : null);
        if (responseModel) {
          setSelectedModel(responseModel);
          setSessions((prev) =>
            prev.map((session) => (session.id === sessionId ? { ...session, model: responseModel } : session)),
          );
        }
      });
      void refreshSessions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "something broke, try again in a sec");
    } finally {
      setPending(false);
      scrollToEnd();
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
      setModelError(`Couldn\u2019t change this chat\u2019s model: ${reason}. The previous model was restored.`);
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
    pending || creatingSession || deletingSessionId !== null || modelUpdatePending || branchingMessageIndex !== null;
  const composerUnavailable =
    conversationLoading || creatingSession || deletingSessionId !== null || modelUpdatePending || branchingMessageIndex !== null;
  const modelReady = Boolean(selectedModel) && (modelsError ? activeSessionId !== null : selectedModelInstalled);
  const canCreateDefaultSession = Boolean(defaultModel) && !modelsError && defaultModelInstalled;
  const safeAssistantName = (typeof assistantName === "string" ? assistantName.trim() : "") || "Jinx";
  const safeAssistantTagline =
    (typeof assistantTagline === "string" ? assistantTagline.trim() : "") || "a local mind with a sharp edge.";

  return (
    <div className="app-page app-route--chat chat-workspace mx-auto flex w-full max-w-[96rem] flex-1 flex-col gap-3 px-3 py-3 sm:px-5 sm:py-4 lg:min-h-0">
      <div className="flex min-h-0 flex-1 flex-col gap-3 lg:grid lg:grid-cols-[17rem_minmax(0,1fr)]">
        <div className="card chat-panel relative order-2 flex min-h-[32rem] min-w-0 flex-col overflow-hidden lg:order-none lg:col-start-2 lg:row-start-1 lg:min-h-0">
        <div className="flex min-w-0 items-center justify-between gap-4 border-b border-rule px-4 py-3 sm:px-5">
          <div className="flex min-w-0 items-center gap-3">
            <span className="grid h-10 w-10 shrink-0 place-items-center rounded-[14px] border border-accent-ink/30 bg-paper-2 text-ink">
              <Logomark size={20} />
            </span>
            <div className="min-w-0">
              <p className="eyebrow">conversation</p>
              <h2 className="truncate font-display text-lg font-semibold tracking-[-0.03em]">{safeAssistantName}</h2>
              <p className="truncate text-xs text-ink-2">{backend ? `via ${backend}` : safeAssistantTagline}</p>
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {backend && (
              <span title={backend} className="mono-label hidden max-w-36 truncate rounded-full bg-paper-2 px-2.5 py-1 sm:block">
                via {backend}
              </span>
            )}
            <button
              type="button"
              aria-expanded={contextOpen}
              aria-controls="character-context-panel"
              onClick={() => openContext()}
              className="btn btn--outline btn--sm inline-flex items-center gap-1.5"
            >
              <svg aria-hidden width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                <path d="m12 3 1.4 5.6L19 10l-5.6 1.4L12 17l-1.4-5.6L5 10l5.6-1.4L12 3Z" />
                <path d="m19 16 .6 2.4L22 19l-2.4.6L19 22l-.6-2.4L16 19l2.4-.6L19 16Z" />
              </svg>
              <span>context</span>
              {contextCount > 0 && <span className="rounded-full bg-ink px-1.5 text-[10px] text-paper">{contextCount}</span>}
            </button>
          </div>
        </div>

        <div
          ref={listRef}
          role="log"
          aria-label="Conversation"
          aria-live="polite"
          aria-busy={conversationLoading || pending}
          className="min-h-0 flex-1 space-y-5 overflow-y-auto px-4 py-5 sm:px-6 sm:py-6"
        >
          {sessionsLoading && !activeSessionId && (
            <p role="status" className="flex h-full items-center justify-center text-sm text-ink-2">
              loading chats…
            </p>
          )}

          {conversationLoading && (
            <p role="status" className="flex h-full items-center justify-center text-sm text-ink-2">
              loading conversation…
            </p>
          )}

          {messages.length === 0 && !pending && !sessionsLoading && !conversationLoading && !sessionsError && !error && (
            <div className="flex min-h-full flex-col items-center justify-center gap-5 px-6 py-8 text-center">
              <div className="relative">
                <span className="grid h-16 w-16 place-items-center rounded-[22px] bg-ink text-paper shadow-[0_10px_30px_oklch(0%_0_0_/_0.12)]">
                  <Logomark size={29} />
                </span>
                <span className="absolute -right-2 -top-2 rounded-full border-2 border-paper bg-accent-ink px-2 py-1 font-mono text-[9px] uppercase tracking-[0.18em] text-paper">
                  local
                </span>
              </div>
              <div className="max-w-md space-y-2">
                <p className="eyebrow">{safeAssistantName} · local conversation</p>
                <h3 className="font-display text-2xl font-semibold tracking-[-0.045em] sm:text-3xl">Start a conversation.</h3>
                <p className="text-sm leading-relaxed text-ink-2">
                  {safeAssistantTagline} Give the room a question, a half-formed thought, or something you want sharpened.
                </p>
              </div>
              <div className="flex max-w-2xl flex-wrap justify-center gap-2 pt-1">
                {SUGGESTIONS.map((s) => (
                  <button
                    key={s}
                    type="button"
                    disabled={sessionControlsPending || conversationLoading || !modelReady}
                    onClick={() => void send(s)}
                    className="btn btn--outline btn--sm"
                  >
                    {s}
                  </button>
                ))}
              </div>
              <p className="mono-label">{contextCount ? `${contextCount} context notes ready` : "nothing leaves this machine"}</p>
            </div>
          )}

          {messages.map((m, index) => (
            <ViewTransition key={m.id} enter="fade-in" default="none">
              <div className={m.role === "user" ? "group flex justify-end" : "group flex items-start gap-2.5"}>
                {m.role === "assistant" && (
                  <span className="mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-[11px] border border-rule bg-paper-2 text-ink">
                    <Logomark size={15} />
                  </span>
                )}
                <div className="max-w-[88%] space-y-1.5">
                  <span className="mono-label block">
                    {m.role === "user" ? userName : safeAssistantName} · {m.time}
                  </span>
                  {m.text && (
                    <div
                      className={
                        m.role === "user"
                          ? "rounded-2xl rounded-tr-sm bg-ink px-4 py-3 text-[15px] leading-relaxed text-paper text-pretty break-words"
                          : "rounded-2xl rounded-tl-sm border border-rule bg-paper-2 px-4 py-3 text-[15px] leading-relaxed text-pretty break-words font-reply"
                      }
                    >
                      <MarkdownMessage>{m.text}</MarkdownMessage>
                    </div>
                  )}
                  {m.attachment && (
                    <figure className="max-w-[34rem] overflow-hidden rounded-2xl rounded-tl-sm border border-rule bg-paper-2">
                      {/* eslint-disable-next-line @next/next/no-img-element -- archive files and local base64 results are already optimized assets */}
                      <img
                        src={
                          m.attachment.image_base64
                            ? `data:image/png;base64,${m.attachment.image_base64}`
                            : `/api/archive/${encodeURIComponent(m.attachment.generation_id)}/file`
                        }
                        alt={m.attachment.prompt}
                        loading="lazy"
                        className="block max-h-[30rem] w-full object-cover"
                      />
                      <figcaption className="space-y-1 border-t border-rule px-3.5 py-2.5">
                        <p className="mono-label">scene · {m.attachment.model}</p>
                        <p className="text-xs leading-relaxed text-ink-2">{m.attachment.prompt}</p>
                      </figcaption>
                    </figure>
                  )}
                  {m.imageError && <p className="text-xs leading-relaxed text-accent-ink">{m.imageError}</p>}
                  <div className="flex min-h-5 items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100">
                    {m.role === "assistant" && m.text && (
                      <button
                        type="button"
                        onClick={() => {
                          addMemory(m.text);
                          openContext("memory");
                        }}
                        className="mono-label rounded px-1.5 py-1 text-ink-2 hover:bg-paper-2 hover:text-ink"
                      >
                        remember
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={sessionControlsPending || !activeSessionId}
                      onClick={() => void branchFromMessage(index)}
                      className="mono-label rounded px-1.5 py-1 text-ink-2 hover:bg-paper-2 hover:text-ink disabled:opacity-40"
                    >
                      {branchingMessageIndex === index ? "branching..." : "branch here"}
                    </button>
                  </div>
                </div>
              </div>
            </ViewTransition>
          ))}

          {pending && (
            <div className="flex items-start gap-2.5">
              <span className="grid h-8 w-8 shrink-0 place-items-center rounded-[11px] border border-rule bg-paper-2 text-ink">
                <Logomark size={15} />
              </span>
              <div className="max-w-[88%] space-y-1.5">
                <span className="mono-label block">{safeAssistantName}</span>
                <p className="rounded-2xl rounded-tl-sm border border-rule bg-paper-2 px-4 py-3 text-[15px] text-ink-2 font-reply">
                  <span className="sr-only">{safeAssistantName} is typing</span>
                  <span aria-hidden className="inline-flex gap-1">
                    <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-ink-2 [animation-delay:0ms]" />
                    <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-ink-2 [animation-delay:150ms]" />
                    <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-ink-2 [animation-delay:300ms]" />
                  </span>
                </p>
              </div>
            </div>
          )}
        </div>

        {error && (
          <p role="alert" className="border-t border-rule px-5 py-2.5 text-sm text-accent-ink">
            {error}
          </p>
        )}

        <form
          name="chat-composer"
          aria-label="Send a message"
          className="chat-composer m-2.5 flex min-w-0 flex-col gap-1.5 rounded-[1.45rem] border border-rule bg-paper-2 p-2.5 sm:m-4 sm:p-3"
          onSubmit={(e) => {
            e.preventDefault();
            void send(draft);
          }}
        >
          <label htmlFor="chat-input" className="sr-only">
            Message
          </label>
          <textarea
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
            className="chat-composer__input min-h-20 max-h-40 w-full min-w-0 resize-y rounded-[1.05rem] border border-transparent bg-transparent px-3 py-2.5 text-[15px] leading-6 text-ink outline-none placeholder:text-ink-2 focus-visible:border-transparent focus-visible:outline-2 focus-visible:outline-accent-ink focus-visible:outline-offset-2"
          />
          <div className="chat-composer__toolbar flex min-w-0 items-center justify-between gap-2 px-1 pb-0.5">
            <div className="flex min-w-0 items-center gap-1.5">
              <button
                type="button"
                aria-pressed={visualsEnabled}
                disabled={
                  !hasInstalledImageModel ||
                  Boolean(imageModelsError) ||
                  pending ||
                  conversationLoading ||
                  creatingSession ||
                  deletingSessionId !== null ||
                  branchingMessageIndex !== null
                }
                title={
                  imageModelsError
                    ? imageModelsError
                    : hasInstalledImageModel
                      ? "Let Jinx render a scene from the current roleplay when it helps."
                      : "Install an image model in Settings to render scenes."
                }
                onClick={() => setVisualsEnabled((current) => !current)}
                className="chat-composer__tool grid h-8 w-8 shrink-0 place-items-center rounded-lg text-ink-2 transition-colors hover:bg-paper hover:text-ink disabled:cursor-not-allowed disabled:opacity-40 aria-pressed:bg-paper aria-pressed:text-ink"
              >
                <svg aria-hidden width="16" height="16" viewBox="0 0 24 24" fill="none">
                  <path d="m12 3 1.4 5.6L19 10l-5.6 1.4L12 17l-1.4-5.6L5 10l5.6-1.4L12 3Z" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" />
                  <path d="m19 16 .6 2.4L22 19l-2.4.6L19 22l-.6-2.4L16 19l2.4-.6L19 16Z" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" />
                </svg>
                <span className="sr-only">{visualsEnabled ? "Disable roleplay visuals" : "Enable roleplay visuals"}</span>
              </button>
              {visualsEnabled && (
                <div className="chat-composer__image-picker min-w-0 max-w-[13rem]">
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
              {!hasInstalledImageModel && !imageModelsError && (
                <span className="mono-label hidden max-w-40 truncate sm:inline">install an image model in Settings</span>
              )}
            </div>
            <div className="flex min-w-0 items-center gap-1.5">
              <div className="chat-composer__chat-picker min-w-0 max-w-[15rem]">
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
              <button
                type="submit"
                aria-label={pending ? "sending" : "send"}
                disabled={pending || composerUnavailable || !draft.trim() || !modelReady}
                className="btn chat-composer__send h-9 w-9 shrink-0 rounded-full p-0"
              >
                <svg aria-hidden width="17" height="17" viewBox="0 0 24 24" fill="none">
                  <path d="M12 18V6m0 0L7.5 10.5M12 6l4.5 4.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
                <span className="sr-only">{pending ? "sending…" : "send"}</span>
              </button>
            </div>
          </div>
        </form>

        {contextOpen && (
          <div id="character-context-panel">
            <CharacterContextPanel
              assistantName={safeAssistantName}
              assistantTagline={safeAssistantTagline}
              modelLabel={selectedModel}
              activeTab={contextTab}
              persona={persona}
              memories={memories}
              lore={lore}
              branchDisabled={sessionControlsPending || conversationLoading || !activeSessionId}
              onTabChange={setContextTab}
              onPersonaChange={(value) => setPersona(value.slice(0, 1600))}
              onAddMemory={addMemory}
              onRemoveMemory={(value) => setMemories((current) => current.filter((memory) => memory !== value))}
              onAddLore={addLore}
              onRemoveLore={(id) => setLore((current) => current.filter((entry) => entry.id !== id))}
              onBranch={() => void branchFromMessage()}
              onClose={() => setContextOpen(false)}
            />
          </div>
        )}
        </div>

        <aside
          aria-labelledby="chat-sessions-heading"
          className="card order-1 flex min-h-[22rem] min-w-0 flex-col overflow-hidden lg:order-none lg:col-start-1 lg:row-start-1 lg:min-h-0"
        >
        <div className="flex items-center justify-between border-b border-rule px-4 py-3.5">
          <div>
            <p className="eyebrow">Conversations</p>
            <h2 id="chat-sessions-heading" className="mt-1 font-display text-base font-semibold tracking-[-0.02em]">
              Your conversations
            </h2>
          </div>
          <button
            type="button"
            disabled={sessionControlsPending || !canCreateDefaultSession}
            onClick={() => void newSession()}
            title={!canCreateDefaultSession ? "Install the saved default chat model in Settings first." : undefined}
            className="btn btn--outline btn--sm"
          >
            {creatingSession ? "creating…" : "+ new"}
          </button>
        </div>
        <div className="border-b border-rule p-2.5">
          <div className="relative">
            <svg
              aria-hidden
              width="16"
              height="16"
              viewBox="0 0 24 24"
              fill="none"
              className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-ink-2"
            >
              <circle cx="11" cy="11" r="6.5" stroke="currentColor" strokeWidth="1.7" />
              <path d="m16 16 4 4" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
            </svg>
            <label htmlFor="conversation-search" className="sr-only">
              Search conversations
            </label>
            <input
              id="conversation-search"
              type="search"
              value={sessionSearch}
              maxLength={120}
              autoComplete="off"
              spellCheck={false}
              aria-busy={sessionsSearching}
              placeholder="Search conversations"
              onChange={(event) => changeSessionSearch(event.target.value)}
              className="field-control h-11 w-full px-9 pr-20 text-sm [&::-webkit-search-cancel-button]:appearance-none"
            />
            {sessionsSearching && (
              <span
                aria-hidden
                className="absolute right-12 top-1/2 h-3.5 w-3.5 -translate-y-1/2 animate-spin rounded-full border border-rule border-t-ink-2"
              />
            )}
            {sessionSearch && (
              <button
                type="button"
                onClick={() => changeSessionSearch("")}
                className="absolute right-0 top-1/2 grid min-h-11 min-w-11 -translate-y-1/2 place-items-center rounded-md text-ink-2 hover:bg-paper-2 hover:text-ink"
                aria-label="Clear conversation search"
              >
                <svg aria-hidden width="13" height="13" viewBox="0 0 24 24" fill="none">
                  <path d="M6 6l12 12M18 6 6 18" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
                </svg>
              </button>
            )}
          </div>
          <span className="sr-only" role="status" aria-live="polite">
            {sessionsSearching
              ? "Searching conversations"
              : sessionSearch.trim()
                ? `${sessions.length} conversation${sessions.length === 1 ? "" : "s"} found`
                : ""}
          </span>
          {sessionActionError && (
            <p role="alert" className="mt-2 px-1 text-xs leading-5 text-accent-ink">
              {sessionActionError}
            </p>
          )}
        </div>
        <div className="min-h-0 flex-1 space-y-1 overflow-y-auto p-2">
          {sessionsLoading && (
            <p role="status" className="px-3 py-4 text-sm text-ink-2">
              loading chats…
            </p>
          )}

          {sessionsError && (
            <div className="flex flex-col items-start gap-3 px-3 py-4">
              <p role="alert" className="text-sm text-accent-ink">
                {sessionsError}
              </p>
              <button
                type="button"
                disabled={sessionsLoading}
                onClick={() => void refreshSessions({ showLoading: true })}
                className="btn btn--outline btn--sm"
              >
                try again
              </button>
            </div>
          )}

          {!sessionsLoading && !sessionsError && !sessionsSearching && sessions.length === 0 && (
            <p className="px-3 py-4 text-sm text-ink-2">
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
        <div className="border-t border-rule px-4 py-3.5">
          <div className="flex items-center gap-3">
            <span className="grid h-9 w-9 shrink-0 place-items-center rounded-[12px] border border-rule bg-paper-2 text-ink">
              <Logomark size={17} />
            </span>
            <div className="min-w-0">
              <p className="eyebrow">Local assistant</p>
              <p className="truncate text-sm font-medium">{safeAssistantName}</p>
              <p className="truncate text-xs text-ink-2">{safeAssistantTagline}</p>
            </div>
          </div>
        </div>
        </aside>
      </div>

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
