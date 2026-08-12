"use client";

import { useState, type FormEvent } from "react";

import { Logomark } from "@/components/Logomark";

export interface LoreEntry {
  id: string;
  title: string;
  keywords: string;
  content: string;
}

export type ContextTab = "overview" | "persona" | "memory" | "lore";

interface CharacterContextPanelProps {
  assistantName: string;
  assistantTagline: string;
  modelLabel: string;
  activeTab: ContextTab;
  persona: string;
  memories: string[];
  lore: LoreEntry[];
  branchDisabled: boolean;
  onTabChange: (tab: ContextTab) => void;
  onPersonaChange: (value: string) => void;
  onAddMemory: (value: string) => void;
  onRemoveMemory: (value: string) => void;
  onAddLore: (entry: Omit<LoreEntry, "id">) => void;
  onRemoveLore: (id: string) => void;
  onBranch: () => void;
  onClose: () => void;
}

function TinyIcon({ name }: { name: "close" | "spark" | "book" | "user" | "memory" | "branch" }) {
  const paths = {
    close: <><path d="m6 6 12 12M18 6 6 18" /></>,
    spark: <><path d="m12 3 1.4 5.6L19 10l-5.6 1.4L12 17l-1.4-5.6L5 10l5.6-1.4L12 3Z" /><path d="m19 16 .6 2.4L22 19l-2.4.6L19 22l-.6-2.4L16 19l2.4-.6L19 16Z" /></>,
    book: <><path d="M5 4.5h10a2 2 0 0 1 2 2v13H7a2 2 0 0 0-2 2v-17Z" /><path d="M7 19.5h12" /></>,
    user: <><circle cx="12" cy="8" r="3" /><path d="M5.5 20c.8-3.2 2.9-5 6.5-5s5.7 1.8 6.5 5" /></>,
    memory: <><path d="M5 5h14v14H5z" /><path d="M8 9h8M8 12h5M8 15h6" /></>,
    branch: <><path d="M7 5v7a5 5 0 0 0 5 5h5" /><path d="m14 14 3 3-3 3" /><circle cx="7" cy="5" r="2" /></>,
  } as const;

  return (
    <svg aria-hidden width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      {paths[name]}
    </svg>
  );
}

const tabs: Array<{ key: ContextTab; label: string; icon: "spark" | "user" | "memory" | "book" }> = [
  { key: "overview", label: "Overview", icon: "spark" },
  { key: "persona", label: "Persona", icon: "user" },
  { key: "memory", label: "Memory", icon: "memory" },
  { key: "lore", label: "Lorebook", icon: "book" },
];

export function CharacterContextPanel({
  assistantName,
  assistantTagline,
  modelLabel,
  activeTab,
  persona,
  memories,
  lore,
  branchDisabled,
  onTabChange,
  onPersonaChange,
  onAddMemory,
  onRemoveMemory,
  onAddLore,
  onRemoveLore,
  onBranch,
  onClose,
}: CharacterContextPanelProps) {
  const [memoryDraft, setMemoryDraft] = useState("");
  const [loreTitle, setLoreTitle] = useState("");
  const [loreKeywords, setLoreKeywords] = useState("");
  const [loreContent, setLoreContent] = useState("");

  function submitMemory(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!memoryDraft.trim()) return;
    onAddMemory(memoryDraft);
    setMemoryDraft("");
  }

  function submitLore(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!loreTitle.trim() || !loreContent.trim()) return;
    onAddLore({ title: loreTitle, keywords: loreKeywords, content: loreContent });
    setLoreTitle("");
    setLoreKeywords("");
    setLoreContent("");
  }

  return (
    <>
      <button
        type="button"
        aria-label="close context panel"
        className="absolute inset-0 z-10 cursor-default bg-black/45 backdrop-blur-[1px]"
        onClick={onClose}
      />
      <aside
        aria-label="Character context"
        className="absolute inset-y-0 right-0 z-20 flex w-[min(23rem,calc(100%-0.75rem))] flex-col overscroll-contain border-l border-border-strong bg-surface-raised shadow-[var(--shadow-floating)]"
      >
        <div className="flex items-start justify-between gap-4 border-b border-border-default px-4 py-3.5">
          <div className="flex min-w-0 items-center gap-3">
            <span className="grid h-9 w-9 shrink-0 place-items-center rounded-md bg-surface-subtle text-text-primary">
              <Logomark size={17} />
            </span>
            <div className="min-w-0">
              <p className="truncate font-display text-base font-semibold tracking-[-0.02em]">{assistantName}</p>
              <p className="truncate text-xs text-text-secondary">{assistantTagline}</p>
            </div>
          </div>
          <button type="button" onClick={onClose} className="icon-button shrink-0" aria-label="Close context panel">
            <TinyIcon name="close" />
          </button>
        </div>

        <div className="grid grid-cols-4 border-b border-border-default p-1.5">
          {tabs.map((tab) => (
            <button
              key={tab.key}
              type="button"
              aria-pressed={activeTab === tab.key}
              onClick={() => onTabChange(tab.key)}
              className={
                "flex min-h-10 flex-col items-center justify-center gap-1 rounded-md px-1 py-1.5 text-[10px] font-medium transition-colors " +
                (activeTab === tab.key ? "bg-surface-selected text-text-primary" : "text-text-secondary hover:bg-surface-hover hover:text-text-primary")
              }
            >
              <TinyIcon name={tab.icon} />
              <span>{tab.label}</span>
            </button>
          ))}
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto p-5">
          {activeTab === "overview" && (
            <div className="space-y-5">
              <div className="space-y-2">
                <p className="eyebrow">Character card</p>
                <p className="text-[15px] leading-relaxed text-text-secondary">
                  {assistantName} is the local voice behind this workspace. Keep the conversation loose, or give it a world to remember.
                </p>
              </div>
              <div className="divide-y divide-border-subtle border-y border-border-subtle">
                <div className="flex items-center justify-between gap-3 py-3">
                  <p className="text-xs text-text-secondary">Running on</p>
                  <p className="max-w-[12rem] truncate font-mono text-xs" title={modelLabel}>{modelLabel || "No model"}</p>
                </div>
                <div className="flex items-center justify-between gap-3 py-3">
                  <p className="text-xs text-text-secondary">Storage</p>
                  <p className="font-mono text-xs">This machine</p>
                </div>
              </div>
              <div className="space-y-1 border-t border-border-subtle pt-3">
                <a href="/settings#assistant" className="flex min-h-11 items-center justify-between rounded-md px-3 text-sm font-medium transition-colors hover:bg-surface-hover">
                  Edit assistant
                  <span aria-hidden>↗</span>
                </a>
                <button type="button" onClick={onBranch} disabled={branchDisabled} className="flex min-h-11 w-full items-center justify-between rounded-md px-3 text-left text-sm font-medium transition-colors hover:bg-surface-hover disabled:opacity-50">
                  Branch this conversation
                  <TinyIcon name="branch" />
                </button>
              </div>
            </div>
          )}

          {activeTab === "persona" && (
            <div className="space-y-4">
              <div>
                <p className="mono-label">Persona</p>
                <h3 className="mt-2 font-display text-lg font-semibold tracking-[-0.02em]">Give the chat a point of view.</h3>
                <p className="mt-2 text-sm leading-relaxed text-text-secondary">This stays on this machine and is included as context when you send a message.</p>
              </div>
              <textarea
                aria-label="Persona context"
                name="persona_context"
                value={persona}
                onChange={(event) => onPersonaChange(event.target.value)}
                rows={9}
                maxLength={1600}
                autoComplete="off"
                placeholder="Call me… I care about… I tend to…"
                className="field-control min-h-52 resize-y text-sm leading-relaxed"
              />
              <p className="mono-label text-right">{persona.length}/1600</p>
            </div>
          )}

          {activeTab === "memory" && (
            <div className="space-y-4">
              <div>
                <p className="mono-label">Memory</p>
                <h3 className="mt-2 font-display text-lg font-semibold tracking-[-0.02em]">Pin the details that matter.</h3>
                <p className="mt-2 text-sm leading-relaxed text-text-secondary">Use this for names, decisions, preferences, or facts you want carried into future chats.</p>
              </div>
              <form onSubmit={submitMemory} className="flex gap-2">
                <input aria-label="Memory" name="memory" autoComplete="off" value={memoryDraft} onChange={(event) => setMemoryDraft(event.target.value)} maxLength={280} placeholder="Add a memory…" className="field-control min-w-0 text-sm" />
                <button type="submit" className="btn btn--outline shrink-0 px-3">Add</button>
              </form>
              <div className="space-y-2">
                {memories.length === 0 && <p className="border-y border-border-subtle py-4 text-sm text-text-secondary">Nothing pinned yet. Save a useful detail from a reply.</p>}
                {memories.map((memory) => (
                  <div key={memory} className="group flex items-start gap-3 border-b border-border-subtle py-3">
                    <span className="mt-0.5 text-accent"><TinyIcon name="memory" /></span>
                    <p className="min-w-0 flex-1 text-sm leading-relaxed">{memory}</p>
                    <button type="button" onClick={() => onRemoveMemory(memory)} aria-label={`Remove memory ${memory}`} className="shrink-0 text-text-secondary opacity-60 transition-opacity hover:text-danger hover:opacity-100">×</button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {activeTab === "lore" && (
            <div className="space-y-4">
              <div>
                <p className="mono-label">Lorebook</p>
                <h3 className="mt-2 font-display text-lg font-semibold tracking-[-0.02em]">Build a small canon.</h3>
                <p className="mt-2 text-sm leading-relaxed text-text-secondary">Lore notes are injected when you chat. Keep them concrete; this is a notebook, not a second system prompt.</p>
              </div>
              <form onSubmit={submitLore} className="space-y-2 border-y border-border-subtle py-3">
                <input aria-label="Lore title" name="lore_title" autoComplete="off" value={loreTitle} onChange={(event) => setLoreTitle(event.target.value)} maxLength={80} placeholder="Entry title…" className="field-control text-sm" />
                <input aria-label="Lore keywords" name="lore_keywords" autoComplete="off" value={loreKeywords} onChange={(event) => setLoreKeywords(event.target.value)} maxLength={120} placeholder="Keywords: names, places, objects…" className="field-control text-sm" />
                <textarea aria-label="Lore content" name="lore_content" autoComplete="off" value={loreContent} onChange={(event) => setLoreContent(event.target.value)} rows={4} maxLength={800} placeholder="Describe what the character should know…" className="field-control text-sm" />
                <button type="submit" className="btn btn--outline btn--sm">Add entry</button>
              </form>
              <div className="space-y-2">
                {lore.length === 0 && <p className="border-b border-border-subtle py-4 text-sm text-text-secondary">No lore yet. Add a location, relationship, or rule of the world.</p>}
                {lore.map((entry) => (
                  <article key={entry.id} className="border-b border-border-subtle py-3">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <h4 className="font-display text-sm font-semibold">{entry.title}</h4>
                        {entry.keywords && <p className="mono-label mt-1">{entry.keywords}</p>}
                      </div>
                      <button type="button" onClick={() => onRemoveLore(entry.id)} aria-label={`Remove lore entry ${entry.title}`} className="text-text-secondary hover:text-danger">×</button>
                    </div>
                    <p className="mt-3 text-sm leading-relaxed text-text-secondary">{entry.content}</p>
                  </article>
                ))}
              </div>
            </div>
          )}
        </div>
      </aside>
    </>
  );
}
