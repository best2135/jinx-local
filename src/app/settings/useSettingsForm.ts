"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

interface SettingsFormOptions {
  initialName: string;
  initialTagline: string;
  initialSystemPrompt: string;
  initialHfToken: string;
  initialChatModel: string;
  settingsAvailable: boolean;
}

interface PersistedSettings {
  name: string;
  tagline: string;
  systemPrompt: string;
  hfToken: string;
  chatModel: string;
}

function readString(value: unknown, fallback: string) {
  return typeof value === "string" ? value : fallback;
}

export function useSettingsForm({
  initialName,
  initialTagline,
  initialSystemPrompt,
  initialHfToken,
  initialChatModel,
  settingsAvailable,
}: SettingsFormOptions) {
  const [name, setName] = useState(initialName);
  const [tagline, setTagline] = useState(initialTagline);
  const [systemPrompt, setSystemPrompt] = useState(initialSystemPrompt);
  const [hfToken, setHfToken] = useState(initialHfToken);
  const [chatModel, setChatModel] = useState(initialChatModel);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [persisted, setPersisted] = useState<PersistedSettings>({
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

  useEffect(() => {
    if (!isDirty) return;
    function warnBeforeUnload(event: BeforeUnloadEvent) {
      event.preventDefault();
      event.returnValue = "";
    }
    window.addEventListener("beforeunload", warnBeforeUnload);
    return () => window.removeEventListener("beforeunload", warnBeforeUnload);
  }, [isDirty]);

  const save = useCallback(async () => {
    if (!settingsAvailable) return;
    setPending(true);
    setError(null);
    setSaved(false);
    try {
      const res = await fetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, tagline, system_prompt: systemPrompt, hf_token: hfToken, chat_model: chatModel }),
      });
      const data: unknown = await res.json().catch(() => null);
      if (!res.ok) {
        const message = data && typeof data === "object" && typeof (data as { error?: unknown }).error === "string"
          ? (data as { error: string }).error
          : "save failed";
        throw new Error(message);
      }
      const payload = data && typeof data === "object" ? (data as Record<string, unknown>) : {};
      const next = {
        name: readString(payload.name, name),
        tagline: readString(payload.tagline, tagline),
        systemPrompt: readString(payload.system_prompt, systemPrompt),
        hfToken: readString(payload.hf_token, hfToken),
        chatModel: readString(payload.chat_model, chatModel),
      };
      setName(next.name);
      setTagline(next.tagline);
      setSystemPrompt(next.systemPrompt);
      setHfToken(next.hfToken);
      setChatModel(next.chatModel);
      setPersisted(next);
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "save failed");
    } finally {
      setPending(false);
    }
  }, [chatModel, hfToken, name, settingsAvailable, systemPrompt, tagline]);

  return {
    name,
    setName,
    tagline,
    setTagline,
    systemPrompt,
    setSystemPrompt,
    hfToken,
    setHfToken,
    chatModel,
    setChatModel,
    pending,
    error,
    saved,
    setSaved,
    persisted,
    isDirty,
    save,
  };
}
