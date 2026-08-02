"use client";

import { startTransition, useEffect, useRef, useState, ViewTransition } from "react";

import { Logomark } from "@/components/Logomark";

interface Message {
  id: string;
  role: "user" | "assistant";
  text: string;
  time: string;
}

interface SessionSummary {
  id: string;
  title: string;
  updated_at: string;
}

const SUGGESTIONS = [
  "what can you actually do?",
  "write me a haiku about discord mods",
  "explain view transitions like i'm five",
];

function timestamp(iso?: string) {
  return new Date(iso ?? Date.now()).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function relativeTime(iso: string) {
  const diffMs = Date.now() - new Date(iso).getTime();
  const mins = Math.round(diffMs / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.round(hours / 24)}d ago`;
}

export function ChatClient({ userName }: { userName: string }) {
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [sessionsLoaded, setSessionsLoaded] = useState(false);
  const [pending, setPending] = useState(false);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [backend, setBackend] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const idRef = useRef(0);

  function nextId() {
    idRef.current += 1;
    return `m${idRef.current}`;
  }

  function scrollToEnd() {
    requestAnimationFrame(() => {
      listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: "smooth" });
    });
  }

  async function refreshSessions(): Promise<SessionSummary[]> {
    const res = await fetch("/api/chat/sessions");
    const data = await res.json();
    if (!res.ok) return [];
    setSessions(data.sessions ?? []);
    return data.sessions ?? [];
  }

  async function openSession(id: string) {
    setActiveSessionId(id);
    setError(null);
    setBackend(null);
    const res = await fetch(`/api/chat/sessions/${id}`);
    const data = await res.json();
    if (!res.ok) {
      setError(data.error ?? "couldn't load that chat");
      return;
    }
    setMessages(
      (data.messages ?? []).map((m: { role: string; message: string; created_at: string }) => ({
        id: nextId(),
        role: m.role === "USER" ? "user" : "assistant",
        text: m.message,
        time: timestamp(m.created_at),
      })),
    );
    scrollToEnd();
  }

  useEffect(() => {
    (async () => {
      const list = await refreshSessions();
      if (list.length > 0) {
        await openSession(list[0].id);
      }
      setSessionsLoaded(true);
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function newSession() {
    setError(null);
    const res = await fetch("/api/chat/sessions", { method: "POST" });
    const data = await res.json();
    if (!res.ok) {
      setError(data.error ?? "couldn't start a new chat");
      return;
    }
    setActiveSessionId(data.session_id);
    setMessages([]);
    setBackend(null);
    setSessions((prev) => [{ id: data.session_id, title: "New chat", updated_at: new Date().toISOString() }, ...prev]);
  }

  async function removeSession(id: string, e: React.MouseEvent) {
    e.stopPropagation();
    await fetch(`/api/chat/sessions/${id}`, { method: "DELETE" });
    setSessions((prev) => prev.filter((s) => s.id !== id));
    if (id === activeSessionId) {
      setActiveSessionId(null);
      setMessages([]);
    }
  }

  async function send(text: string) {
    const trimmed = text.trim();
    if (!trimmed || pending) return;

    let sessionId = activeSessionId;
    if (!sessionId) {
      const res = await fetch("/api/chat/sessions", { method: "POST" });
      const data = await res.json();
      if (!res.ok) {
        setError(data.error ?? "couldn't start a new chat");
        return;
      }
      sessionId = data.session_id;
      setActiveSessionId(sessionId);
      setSessions((prev) => [{ id: sessionId!, title: "New chat", updated_at: new Date().toISOString() }, ...prev]);
    }

    const userMessage: Message = { id: nextId(), role: "user", text: trimmed, time: timestamp() };
    startTransition(() => {
      setMessages((prev) => [...prev, userMessage]);
    });
    setDraft("");
    setPending(true);
    setError(null);
    scrollToEnd();

    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: trimmed, sessionId }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "something broke");
      const assistantMessage: Message = {
        id: nextId(),
        role: "assistant",
        text: data.reply,
        time: timestamp(),
      };
      startTransition(() => {
        setMessages((prev) => [...prev, assistantMessage]);
        setBackend(data.backend ?? null);
      });
      void refreshSessions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "something broke, try again in a sec");
    } finally {
      setPending(false);
      scrollToEnd();
    }
  }

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-6 px-6 py-8 lg:grid lg:min-h-0 lg:grid-cols-12">
      <aside className="card flex max-h-64 flex-col overflow-hidden lg:col-span-3 lg:max-h-none">
        <div className="flex items-center justify-between border-b border-rule px-4 py-3.5">
          <h2 className="mono-label">your chats</h2>
          <button type="button" onClick={() => void newSession()} className="btn btn--outline btn--sm">
            + new
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto p-2">
          {sessionsLoaded && sessions.length === 0 && (
            <p className="px-3 py-4 text-sm text-ink-2">no chats yet — start one below.</p>
          )}
          {sessions.map((s) => (
            <div
              key={s.id}
              className={
                "group flex items-center gap-1 rounded-lg transition-colors " +
                (s.id === activeSessionId ? "bg-paper-2 text-ink" : "text-ink-2 hover:bg-paper-2/60")
              }
            >
              <button
                type="button"
                onClick={() => void openSession(s.id)}
                className="min-w-0 flex-1 px-3 py-2.5 text-left text-sm"
              >
                <span className="block truncate">{s.title}</span>
                <span className="mono-label block">{relativeTime(s.updated_at)}</span>
              </button>
              <button
                type="button"
                onClick={(e) => void removeSession(s.id, e)}
                className="shrink-0 rounded px-2 py-2.5 text-ink-2 opacity-0 hover:text-accent-ink focus-visible:opacity-100 group-hover:opacity-100"
                aria-label={`delete ${s.title}`}
              >
                ×
              </button>
            </div>
          ))}
        </div>
      </aside>

      <div className="card flex min-h-[32rem] flex-col overflow-hidden lg:col-span-9 lg:min-h-0">
        <div className="flex items-center justify-between border-b border-rule px-5 py-3.5">
          <h1 className="font-display text-base font-semibold">chat</h1>
          {backend && <span className="mono-label rounded-full bg-paper-2 px-2.5 py-1">via {backend}</span>}
        </div>

        <div ref={listRef} className="min-h-0 flex-1 space-y-4 overflow-y-auto p-5" aria-live="polite">
          {messages.length === 0 && !pending && (
            <div className="flex h-full flex-col items-center justify-center gap-4 px-6 text-center">
              <span className="grid h-12 w-12 place-items-center rounded-full bg-paper-2 text-ink">
                <Logomark size={22} />
              </span>
              <div className="space-y-1">
                <p className="font-display text-lg font-semibold">say something, {userName.toLowerCase()}</p>
                <p className="text-sm text-ink-2">
                  each chat is saved on its own — start a new one any time, switch back whenever.
                </p>
              </div>
              <div className="flex flex-wrap justify-center gap-2 pt-2">
                {SUGGESTIONS.map((s) => (
                  <button key={s} type="button" onClick={() => void send(s)} className="btn btn--outline btn--sm">
                    {s}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((m) => (
            <ViewTransition key={m.id} enter="fade-in" default="none">
              <div className={m.role === "user" ? "flex justify-end" : "flex items-start gap-2"}>
                {m.role === "assistant" && (
                  <span className="mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-full bg-paper-2 text-ink">
                    <Logomark size={14} />
                  </span>
                )}
                <div className="max-w-[85%] space-y-1">
                  <span className="mono-label block">
                    {m.role === "user" ? "you" : "jinx"} · {m.time}
                  </span>
                  <p
                    className={
                      m.role === "user"
                        ? "rounded-2xl rounded-tr-md bg-ink px-4 py-2.5 text-[15px] text-paper text-pretty break-words"
                        : "rounded-2xl rounded-tl-md bg-paper-2 px-4 py-2.5 text-[15px] text-pretty break-words font-reply"
                    }
                  >
                    {m.text}
                  </p>
                </div>
              </div>
            </ViewTransition>
          ))}

          {pending && (
            <div className="flex items-start gap-2">
              <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-paper-2 text-ink">
                <Logomark size={14} />
              </span>
              <div className="max-w-[85%] space-y-1">
                <span className="mono-label block">jinx</span>
                <p className="rounded-2xl rounded-tl-md bg-paper-2 px-4 py-2.5 text-[15px] text-ink-2 font-reply">
                  <span className="sr-only">jinx is typing</span>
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
          className="flex gap-2 border-t border-rule p-3.5"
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
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void send(draft);
              }
            }}
            rows={1}
            placeholder="say something…"
            autoComplete="off"
            className="flex-1 resize-none rounded-lg border border-rule bg-paper px-3.5 py-2.5 text-[15px] outline-none focus-visible:border-accent-ink"
          />
          <button type="submit" disabled={pending || !draft.trim()} className="btn">
            send
          </button>
        </form>
      </div>
    </div>
  );
}
