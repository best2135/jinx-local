"use client";

import { useState } from "react";

export function SettingsClient({
  initialName,
  initialSystemPrompt,
}: {
  initialName: string;
  initialSystemPrompt: string;
}) {
  const [name, setName] = useState(initialName);
  const [systemPrompt, setSystemPrompt] = useState(initialSystemPrompt);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  async function save() {
    setPending(true);
    setError(null);
    setSaved(false);
    try {
      const res = await fetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, system_prompt: systemPrompt }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "save failed");
      setName(data.name);
      setSystemPrompt(data.system_prompt);
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "save failed");
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="mx-auto w-full max-w-3xl px-6 py-8">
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

          {error && <p className="text-sm text-accent-ink">{error}</p>}
          {saved && !error && <p className="text-sm text-ink-2">saved.</p>}

          <div className="flex items-center gap-3">
            <button type="submit" disabled={pending} className="btn">
              {pending ? "saving…" : "save"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
