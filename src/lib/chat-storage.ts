export const CHAT_CONTEXT_STORAGE_KEY = "jinx.chat-context.v1";
export const VISUALS_STORAGE_KEY = "jinx.chat-visuals.v1";
export const CHAT_IMAGE_DRAFT_STORAGE_KEY = "jinx.chat-image-draft.v1";

const STORAGE_VERSION = 1;

export interface LoreEntry {
  id: string;
  title: string;
  keywords: string;
  content: string;
}

export interface StoredChatContext {
  persona: string;
  memories: string[];
  lore: LoreEntry[];
}

export interface ChatImageDraft {
  prompt: string;
  mode: "image_generate" | "image_edit";
  generationId?: string;
}

const EMPTY_CONTEXT: StoredChatContext = { persona: "", memories: [], lore: [] };

function readEnvelope<T>(raw: string): T | null {
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return null;
    const envelope = parsed as { version?: unknown; value?: unknown };
    return envelope.version === STORAGE_VERSION ? (envelope.value as T) : null;
  } catch {
    return null;
  }
}

function sanitizeContext(value: unknown): StoredChatContext {
  if (!value || typeof value !== "object") return EMPTY_CONTEXT;
  const candidate = value as Partial<StoredChatContext>;
  const persona = typeof candidate.persona === "string" ? candidate.persona.slice(0, 1600) : "";
  const memories = Array.isArray(candidate.memories)
    ? candidate.memories
        .filter((entry): entry is string => typeof entry === "string")
        .map((entry) => entry.slice(0, 280))
        .slice(0, 24)
    : [];
  const lore = Array.isArray(candidate.lore)
    ? candidate.lore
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
          id: entry.id.slice(0, 120),
          title: entry.title.slice(0, 80),
          keywords: entry.keywords.slice(0, 120),
          content: entry.content.slice(0, 800),
        }))
        .slice(0, 24)
    : [];
  return { persona, memories, lore };
}

/**
 * Read chat context with a small version envelope. Legacy raw objects are
 * accepted once so existing users do not lose their persona or lorebook.
 */
export function loadChatContext(): StoredChatContext {
  try {
    const raw = window.localStorage.getItem(CHAT_CONTEXT_STORAGE_KEY);
    if (!raw) return EMPTY_CONTEXT;
    const versioned = readEnvelope<StoredChatContext>(raw);
    if (versioned) return sanitizeContext(versioned);
    return sanitizeContext(JSON.parse(raw) as unknown);
  } catch {
    return EMPTY_CONTEXT;
  }
}

export function saveChatContext(context: StoredChatContext) {
  try {
    window.localStorage.setItem(
      CHAT_CONTEXT_STORAGE_KEY,
      JSON.stringify({ version: STORAGE_VERSION, value: sanitizeContext(context) }),
    );
  } catch {
    // Local persistence is optional; blocked storage must not break chat.
  }
}

export function loadVisualPreference(defaultValue: boolean): boolean {
  try {
    const raw = window.localStorage.getItem(VISUALS_STORAGE_KEY);
    if (raw === "1" || raw === "0") return raw === "1";
    const versioned = readEnvelope<string>(raw ?? "");
    return versioned === "1" || versioned === "0" ? versioned === "1" : defaultValue;
  } catch {
    return defaultValue;
  }
}

export function saveVisualPreference(enabled: boolean) {
  try {
    window.localStorage.setItem(
      VISUALS_STORAGE_KEY,
      JSON.stringify({ version: STORAGE_VERSION, value: enabled ? "1" : "0" }),
    );
  } catch {
    // Local persistence is optional; blocked storage must not break chat.
  }
}

/** Pass a local archive prompt into the chat composer without putting image
 * bytes in storage. The composer resolves generationId through the protected
 * archive route after navigation. */
export function saveChatImageDraft(draft: ChatImageDraft) {
  try {
    window.sessionStorage.setItem(
      CHAT_IMAGE_DRAFT_STORAGE_KEY,
      JSON.stringify({ version: STORAGE_VERSION, value: draft }),
    );
  } catch {
    // Session persistence is optional; the archive remains usable without it.
  }
}

export function consumeChatImageDraft(): ChatImageDraft | null {
  try {
    const raw = window.sessionStorage.getItem(CHAT_IMAGE_DRAFT_STORAGE_KEY);
    if (!raw) return null;
    window.sessionStorage.removeItem(CHAT_IMAGE_DRAFT_STORAGE_KEY);
    const value = readEnvelope<ChatImageDraft>(raw);
    if (!value || typeof value.prompt !== "string" || !value.prompt.trim()) return null;
    if (value.mode !== "image_generate" && value.mode !== "image_edit") return null;
    return {
      prompt: value.prompt.slice(0, 4000),
      mode: value.mode,
      ...(typeof value.generationId === "string" && value.generationId ? { generationId: value.generationId } : {}),
    };
  } catch {
    return null;
  }
}
