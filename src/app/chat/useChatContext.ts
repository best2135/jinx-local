"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import type { ContextTab, LoreEntry } from "@/components/CharacterContextPanel";
import { loadChatContext, saveChatContext } from "@/lib/chat-storage";

function makeContextId(prefix: string) {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export function useChatContext() {
  const [contextOpen, setContextOpen] = useState(false);
  const [contextTab, setContextTab] = useState<ContextTab>("overview");
  const [persona, setPersona] = useState("");
  const [memories, setMemories] = useState<string[]>([]);
  const [lore, setLore] = useState<LoreEntry[]>([]);
  const [hydrated, setHydrated] = useState(false);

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
    let active = true;
    const stored = loadChatContext();
    queueMicrotask(() => {
      if (!active) return;
      setPersona(stored.persona);
      setMemories(stored.memories);
      setLore(stored.lore);
      setHydrated(true);
    });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (hydrated) saveChatContext({ persona, memories, lore });
  }, [hydrated, lore, memories, persona]);

  const addMemory = useCallback((value: string) => {
    const trimmed = value.trim().slice(0, 280);
    if (!trimmed) return;
    setMemories((current) => {
      if (current.some((memory) => memory.toLowerCase() === trimmed.toLowerCase())) return current;
      return [...current, trimmed].slice(-24);
    });
  }, []);

  const addLore = useCallback((entry: Omit<LoreEntry, "id">) => {
    const title = entry.title.trim().slice(0, 80);
    const content = entry.content.trim().slice(0, 800);
    if (!title || !content) return;
    setLore((current) =>
      [
        ...current,
        {
          id: makeContextId("lore"),
          title,
          keywords: entry.keywords.trim().slice(0, 120),
          content,
        },
      ].slice(-24),
    );
  }, []);

  const openContext = useCallback((tab: ContextTab = "overview") => {
    setContextTab(tab);
    setContextOpen(true);
  }, []);

  const removeMemory = useCallback((value: string) => {
    setMemories((current) => current.filter((memory) => memory !== value));
  }, []);

  const removeLore = useCallback((id: string) => {
    setLore((current) => current.filter((entry) => entry.id !== id));
  }, []);

  return {
    contextOpen,
    contextTab,
    contextPrompt,
    contextCount,
    persona,
    memories,
    lore,
    setContextOpen,
    setContextTab,
    setPersona,
    addMemory,
    addLore,
    removeMemory,
    removeLore,
    openContext,
  };
}
