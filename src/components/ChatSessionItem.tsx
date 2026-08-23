"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { Bot, Check, MoreVertical, Pencil, Pin, PinOff, Trash2, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

export interface ChatSessionSummary {
  id: string;
  title: string;
  updated_at: string;
  model: string;
  workflow?: string;
  pinned: boolean;
  internet_enabled?: boolean | null;
  character_id?: string | null;
  character_name?: string | null;
  character_locked?: boolean;
  snippet?: string | null;
}

interface ChatSessionItemProps {
  session: ChatSessionSummary;
  active: boolean;
  loading: boolean;
  disabled: boolean;
  mutating: boolean;
  onOpen: () => void;
  onTogglePin: () => void;
  onRename: (title: string) => Promise<boolean>;
  onDelete: () => void;
}

const relativeTimeFormatter = new Intl.RelativeTimeFormat(undefined, {
  numeric: "auto",
  style: "short",
});

function relativeTime(iso: string) {
  const time = new Date(iso).getTime();
  if (Number.isNaN(time)) return "recently";

  const seconds = (time - Date.now()) / 1000;
  const absoluteSeconds = Math.abs(seconds);
  if (absoluteSeconds < 45) return relativeTimeFormatter.format(0, "second");
  if (absoluteSeconds < 3600) return relativeTimeFormatter.format(Math.round(seconds / 60), "minute");
  if (absoluteSeconds < 86400) return relativeTimeFormatter.format(Math.round(seconds / 3600), "hour");
  return relativeTimeFormatter.format(Math.round(seconds / 86400), "day");
}

export function ChatSessionItem({
  session,
  active,
  loading,
  disabled,
  mutating,
  onOpen,
  onTogglePin,
  onRename,
  onDelete,
}: ChatSessionItemProps) {
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(session.title);
  const inputRef = useRef<HTMLInputElement>(null);
  const menuTriggerRef = useRef<HTMLButtonElement>(null);
  const preventNextAutoFocus = useRef(false);

  function restoreMenuTriggerFocus() {
    requestAnimationFrame(() => menuTriggerRef.current?.focus());
  }

  function cancelRename() {
    setTitle(session.title);
    setEditing(false);
    restoreMenuTriggerFocus();
  }

  useEffect(() => {
    if (editing) {
      inputRef.current?.focus();
      inputRef.current?.select();
    }
  }, [editing]);

  async function submitRename(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const nextTitle = title.trim();
    if (!nextTitle || nextTitle === session.title) {
      cancelRename();
      return;
    }
    if (await onRename(nextTitle)) {
      setEditing(false);
      restoreMenuTriggerFocus();
    }
  }

  return (
    <div
      className={cn(
        "group overflow-hidden rounded-lg border border-transparent transition-colors",
        active ? "bg-muted text-foreground" : "text-muted-foreground hover:bg-muted/60",
      )}
    >
      <div className="flex min-w-0 items-stretch gap-0.5">
        {editing ? (
          <form onSubmit={submitRename} className="flex min-w-0 flex-1 items-center gap-1 p-1.5">
            <label className="sr-only" htmlFor={`rename-session-${session.id}`}>
              Conversation title
            </label>
            <Input
              ref={inputRef}
              id={`rename-session-${session.id}`}
              value={title}
              maxLength={120}
              disabled={mutating}
              onChange={(event) => setTitle(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  event.currentTarget.form?.requestSubmit();
                  return;
                }
                if (event.key === "Escape") {
                  event.preventDefault();
                  cancelRename();
                }
              }}
              className="h-9 min-w-0 flex-1 px-2.5 text-sm"
            />
            <Button
              type="submit"
              variant="ghost"
              size="icon-sm"
              disabled={mutating || !title.trim()}
              aria-label="Save conversation title"
            >
              <Check />
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              disabled={mutating}
              onClick={cancelRename}
              aria-label="Cancel rename"
            >
              <X />
            </Button>
          </form>
        ) : (
          <>
            <button
              type="button"
              aria-current={active ? "true" : undefined}
              aria-busy={loading}
              disabled={disabled || loading}
              onClick={onOpen}
              className="min-h-12 min-w-0 flex-1 px-3 py-2.5 text-left text-sm disabled:cursor-wait"
            >
              <span className="flex min-w-0 items-center gap-1.5">
                {session.pinned && (
                  <span className="shrink-0 text-primary" title="Pinned conversation">
                    <Pin className="size-3.5 fill-current" />
                  </span>
                )}
                {session.character_id && (
                  <span className="shrink-0 text-muted-foreground" title={session.character_name ?? "Character chat"}>
                    <Bot className="size-3.5" />
                  </span>
                )}
                <span className="block truncate text-foreground">{session.title}</span>
              </span>
              {session.snippet ? (
                <span className="mt-0.5 line-clamp-2 block text-xs leading-4 text-muted-foreground">{session.snippet}</span>
              ) : (
                <span className="mt-0.5 block truncate font-mono text-xs text-muted-foreground">
                  {loading ? "loading..." : relativeTime(session.updated_at)}
                </span>
              )}
            </button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  ref={menuTriggerRef}
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  disabled={disabled || mutating}
                  aria-label={`Actions for ${session.title}`}
                  className="shrink-0 self-center text-muted-foreground opacity-60 hover:opacity-100 focus-visible:opacity-100"
                >
                  <MoreVertical />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent
                align="end"
                onCloseAutoFocus={(event) => {
                  if (preventNextAutoFocus.current) {
                    event.preventDefault();
                    preventNextAutoFocus.current = false;
                  }
                }}
              >
                <DropdownMenuItem disabled={mutating} onSelect={() => onTogglePin()}>
                  {session.pinned ? <PinOff /> : <Pin />}
                  {session.pinned ? "Unpin" : "Pin"}
                </DropdownMenuItem>
                <DropdownMenuItem
                  disabled={mutating}
                  onSelect={() => {
                    preventNextAutoFocus.current = true;
                    setTitle(session.title);
                    setEditing(true);
                  }}
                >
                  <Pencil />
                  Rename
                </DropdownMenuItem>
                <DropdownMenuItem variant="destructive" disabled={mutating} onSelect={() => onDelete()}>
                  <Trash2 />
                  Delete
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </>
        )}
      </div>
    </div>
  );
}
