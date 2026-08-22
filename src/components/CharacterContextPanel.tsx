"use client";

import { useState, type FormEvent } from "react";
import { BookOpen, Brain, ExternalLink, GitBranch, Sparkles, User, X } from "lucide-react";

import { Logomark } from "@/components/Logomark";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";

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

const TABS: Array<{ key: ContextTab; label: string; Icon: typeof Sparkles }> = [
  { key: "overview", label: "overview", Icon: Sparkles },
  { key: "persona", label: "persona", Icon: User },
  { key: "memory", label: "memory", Icon: Brain },
  { key: "lore", label: "lorebook", Icon: BookOpen },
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
    <div className="pointer-events-none absolute inset-0 z-10 flex justify-end overflow-hidden">
      <button
        type="button"
        aria-label="close context panel"
        className="pointer-events-auto absolute inset-0 cursor-default bg-foreground/10 backdrop-blur-[1px] lg:hidden"
        onClick={onClose}
      />
      <aside
        aria-label="Character context"
        className="pointer-events-auto relative z-20 flex h-full max-h-full w-full max-w-[26rem] flex-col overflow-hidden border-l bg-background shadow-[-16px_0_40px_oklch(0%_0_0_/_0.12)] sm:w-[min(26rem,calc(100%-1rem))]"
      >
        <div className="flex items-start justify-between gap-4 border-b px-5 py-4">
          <div className="flex min-w-0 items-center gap-3">
            <span className="grid h-10 w-10 shrink-0 place-items-center rounded-[14px] border bg-muted text-foreground">
              <Logomark size={19} />
            </span>
            <div className="min-w-0">
              <p className="truncate font-display text-base font-semibold tracking-[-0.02em]">{assistantName}</p>
              <p className="truncate text-xs text-muted-foreground">{assistantTagline}</p>
            </div>
          </div>
          <Button variant="outline" size="icon" onClick={onClose} className="shrink-0" aria-label="close context panel">
            <X />
          </Button>
        </div>

        <Tabs value={activeTab} onValueChange={(value) => onTabChange(value as ContextTab)} className="min-h-0 flex-1 gap-0">
          <TabsList className="grid h-auto! w-full grid-cols-4 gap-1.5 rounded-none border-b bg-transparent px-5 py-2.5">
            {TABS.map(({ key, label, Icon }) => (
              <TabsTrigger
                key={key}
                value={key}
                className="flex h-auto min-h-10 flex-col items-center justify-center gap-1 rounded-lg px-1 py-1.5 text-[10px] font-medium data-active:bg-primary data-active:text-primary-foreground data-active:shadow-none dark:data-active:bg-primary dark:data-active:text-primary-foreground"
              >
                <Icon className="size-4" />
                <span>{label}</span>
              </TabsTrigger>
            ))}
          </TabsList>

          <TabsContent value="overview" className="min-h-0 flex-1 overflow-y-auto p-5">
            <div className="space-y-4">
              <div>
                <p className="font-mono text-xs uppercase tracking-wide text-muted-foreground">character card</p>
                <h3 className="mt-2 font-display text-lg font-semibold tracking-[-0.02em]">{assistantName}, running locally.</h3>
                <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
                  {assistantName} is the local voice behind this workspace. Keep the conversation loose, or give it a world to remember.
                </p>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div className="rounded-xl border bg-muted p-3">
                  <p className="font-mono text-xs text-muted-foreground">running on</p>
                  <p className="mt-2 truncate text-sm font-medium" title={modelLabel}>{modelLabel || "no model"}</p>
                </div>
                <div className="rounded-xl border bg-muted p-3">
                  <p className="font-mono text-xs text-muted-foreground">storage</p>
                  <p className="mt-2 text-sm font-medium">this machine</p>
                </div>
              </div>
              <div className="space-y-2 border-t pt-4">
                <p className="font-mono text-xs uppercase tracking-wide text-muted-foreground">quick actions</p>
                <a href="/settings#assistant" className="flex min-h-11 items-center justify-between rounded-xl border px-3 text-sm font-medium transition-colors hover:bg-muted">
                  edit character card
                  <ExternalLink className="size-4" />
                </a>
                <Button
                  type="button"
                  variant="outline"
                  onClick={onBranch}
                  disabled={branchDisabled}
                  className="flex min-h-11 w-full items-center justify-between rounded-xl px-3 font-normal"
                >
                  branch this conversation
                  <GitBranch className="size-4" />
                </Button>
              </div>
            </div>
          </TabsContent>

          <TabsContent value="persona" className="min-h-0 flex-1 overflow-y-auto p-5">
            <div className="space-y-4">
              <div>
                <p className="font-mono text-xs uppercase tracking-wide text-muted-foreground">who is speaking</p>
                <h3 className="mt-2 font-display text-lg font-semibold tracking-[-0.02em]">Give the chat a point of view.</h3>
                <p className="mt-2 text-sm leading-relaxed text-muted-foreground">This stays on this machine and is included as context when you send a message.</p>
              </div>
              <Textarea
                value={persona}
                onChange={(event) => onPersonaChange(event.target.value)}
                rows={9}
                maxLength={1600}
                placeholder="Call me… I care about… I tend to…"
                className="min-h-52 resize-y text-sm leading-relaxed"
              />
              <p className="text-right font-mono text-xs text-muted-foreground">{persona.length}/1600</p>
            </div>
          </TabsContent>

          <TabsContent value="memory" className="min-h-0 flex-1 overflow-y-auto p-5">
            <div className="space-y-4">
              <div>
                <p className="font-mono text-xs uppercase tracking-wide text-muted-foreground">things worth keeping</p>
                <h3 className="mt-2 font-display text-lg font-semibold tracking-[-0.02em]">Pin the details that matter.</h3>
                <p className="mt-2 text-sm leading-relaxed text-muted-foreground">Use this for names, decisions, preferences, or facts you want carried into future chats.</p>
              </div>
              <form onSubmit={submitMemory} className="flex gap-2">
                <Input value={memoryDraft} onChange={(event) => setMemoryDraft(event.target.value)} maxLength={280} placeholder="Add a memory" className="min-w-0 text-sm" />
                <Button type="submit" variant="outline" className="shrink-0 px-3" aria-label="add memory">
                  add
                </Button>
              </form>
              <div className="space-y-2">
                {memories.length === 0 && <p className="rounded-xl border border-dashed p-3 text-sm text-muted-foreground">Nothing pinned yet. Save a useful detail from a reply.</p>}
                {memories.map((memory) => (
                  <div key={memory} className="group flex items-start gap-3 rounded-xl border bg-muted p-3">
                    <span className="mt-0.5 text-primary"><Brain className="size-4" /></span>
                    <p className="min-w-0 flex-1 text-sm leading-relaxed">{memory}</p>
                    <button type="button" onClick={() => onRemoveMemory(memory)} aria-label={`remove memory ${memory}`} className="shrink-0 text-muted-foreground opacity-60 transition-opacity hover:text-destructive hover:opacity-100">
                      <X className="size-4" />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          </TabsContent>

          <TabsContent value="lore" className="min-h-0 flex-1 overflow-y-auto p-5">
            <div className="space-y-4">
              <div>
                <p className="font-mono text-xs uppercase tracking-wide text-muted-foreground">world notes</p>
                <h3 className="mt-2 font-display text-lg font-semibold tracking-[-0.02em]">Build a small canon.</h3>
                <p className="mt-2 text-sm leading-relaxed text-muted-foreground">Lore notes are injected when you chat. Keep them concrete; this is a notebook, not a second system prompt.</p>
              </div>
              <form onSubmit={submitLore} className="space-y-2 rounded-xl border bg-muted p-3">
                <Input value={loreTitle} onChange={(event) => setLoreTitle(event.target.value)} maxLength={80} placeholder="Entry title" className="bg-background text-sm" />
                <Input value={loreKeywords} onChange={(event) => setLoreKeywords(event.target.value)} maxLength={120} placeholder="Keywords: names, places, objects" className="bg-background text-sm" />
                <Textarea value={loreContent} onChange={(event) => setLoreContent(event.target.value)} rows={4} maxLength={800} placeholder="What should the character know?" className="bg-background text-sm" />
                <Button type="submit" variant="outline" size="sm">
                  add entry
                </Button>
              </form>
              <div className="space-y-2">
                {lore.length === 0 && <p className="rounded-xl border border-dashed p-3 text-sm text-muted-foreground">No lore yet. Add a location, relationship, or rule of the world.</p>}
                {lore.map((entry) => (
                  <article key={entry.id} className="rounded-xl border p-3">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <h4 className="font-display text-sm font-semibold">{entry.title}</h4>
                        {entry.keywords && <p className="mt-1 font-mono text-xs text-muted-foreground">{entry.keywords}</p>}
                      </div>
                      <button type="button" onClick={() => onRemoveLore(entry.id)} aria-label={`remove lore entry ${entry.title}`} className="text-muted-foreground hover:text-destructive">
                        <X className="size-4" />
                      </button>
                    </div>
                    <p className="mt-3 text-sm leading-relaxed text-muted-foreground">{entry.content}</p>
                  </article>
                ))}
              </div>
            </div>
          </TabsContent>
        </Tabs>
      </aside>
    </div>
  );
}
