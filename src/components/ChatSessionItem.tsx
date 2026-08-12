"use client";

import { FormEvent, useEffect, useRef, useState } from "react";

export interface ChatSessionSummary {
  id: string;
  title: string;
  updated_at: string;
  model: string;
  pinned: boolean;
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

function PinIcon({ filled = false }: { filled?: boolean }) {
  return (
    <svg aria-hidden width="14" height="14" viewBox="0 0 24 24" fill={filled ? "currentColor" : "none"}>
      <path
        d="m9 4 6 0-.8 5 2.8 3v1H7v-1l2.8-3L9 4Z"
        stroke="currentColor"
        strokeWidth="1.7"
        strokeLinejoin="round"
      />
      <path d="M12 13v7" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
    </svg>
  );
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
  const [menuOpen, setMenuOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(session.title);
  const itemRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const menuTriggerRef = useRef<HTMLButtonElement>(null);

  function restoreMenuTriggerFocus() {
    requestAnimationFrame(() => menuTriggerRef.current?.focus());
  }

  function cancelRename() {
    setTitle(session.title);
    setEditing(false);
    restoreMenuTriggerFocus();
  }

  useEffect(() => {
    if (!menuOpen) return;

    function closeOnOutsidePointer(event: PointerEvent) {
      if (!itemRef.current?.contains(event.target as Node)) setMenuOpen(false);
    }

    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setMenuOpen(false);
        restoreMenuTriggerFocus();
      }
    }

    document.addEventListener("pointerdown", closeOnOutsidePointer);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOnOutsidePointer);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [menuOpen]);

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
      ref={itemRef}
      className={
        "group overflow-hidden rounded-md border transition-colors " +
        (active ? "border-border-strong bg-surface-selected text-text-primary" : "border-transparent text-text-secondary hover:bg-surface-hover")
      }
    >
      <div className="flex min-w-0 items-stretch gap-0.5">
        {editing ? (
          <form onSubmit={submitRename} className="flex min-w-0 flex-1 items-center gap-1 p-1.5">
            <label className="sr-only" htmlFor={`rename-session-${session.id}`}>
              Conversation title
            </label>
            <input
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
              className="field-control h-9 min-w-0 flex-1 px-2.5 text-sm"
            />
            <button
              type="submit"
              disabled={mutating || !title.trim()}
              className="grid min-h-11 min-w-11 place-items-center rounded-[var(--radius-control)] text-text-secondary hover:bg-surface-hover hover:text-text-primary disabled:opacity-40"
              aria-label="Save conversation title"
            >
              <svg aria-hidden width="15" height="15" viewBox="0 0 24 24" fill="none">
                <path d="m5 12 4 4L19 6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
            <button
              type="button"
              disabled={mutating}
              onClick={cancelRename}
              className="grid min-h-11 min-w-11 place-items-center rounded-[var(--radius-control)] text-text-secondary hover:bg-surface-hover hover:text-text-primary disabled:opacity-40"
              aria-label="Cancel rename"
            >
              <svg aria-hidden width="14" height="14" viewBox="0 0 24 24" fill="none">
                <path d="M6 6l12 12M18 6 6 18" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
              </svg>
            </button>
          </form>
        ) : (
          <>
            <button
              ref={menuTriggerRef}
              type="button"
              aria-current={active ? "true" : undefined}
              aria-busy={loading}
              disabled={disabled || loading}
              onClick={onOpen}
              className="min-h-12 min-w-0 flex-1 px-3 py-2.5 text-left text-sm disabled:cursor-wait"
            >
              <span className="flex min-w-0 items-center gap-1.5">
                {session.pinned && (
                  <span className="shrink-0 text-accent" title="Pinned conversation">
                    <PinIcon filled />
                  </span>
                )}
                <span className="block truncate text-text-primary">{session.title}</span>
              </span>
              {session.snippet ? (
                <span className="mt-0.5 line-clamp-2 block text-xs leading-4 text-text-secondary">{session.snippet}</span>
              ) : (
                <span className="mono-label mt-0.5 block truncate" title={session.model}>
                  {loading ? "Loading…" : session.model || relativeTime(session.updated_at)}
                </span>
              )}
            </button>
            <button
              type="button"
              disabled={disabled || mutating}
              aria-label={`Actions for ${session.title}`}
              aria-expanded={menuOpen}
              aria-controls={`session-actions-${session.id}`}
              onClick={() => setMenuOpen((open) => !open)}
              className="grid min-h-11 min-w-11 shrink-0 place-items-center rounded-[var(--radius-control)] text-text-secondary opacity-60 transition-opacity hover:bg-surface-hover hover:text-text-primary hover:opacity-100 focus-visible:opacity-100 disabled:opacity-40"
            >
              <svg aria-hidden width="17" height="17" viewBox="0 0 24 24" fill="currentColor">
                <circle cx="5" cy="12" r="1.6" />
                <circle cx="12" cy="12" r="1.6" />
                <circle cx="19" cy="12" r="1.6" />
              </svg>
            </button>
          </>
        )}
      </div>

      {menuOpen && !editing && (
        <div
          id={`session-actions-${session.id}`}
          role="group"
          aria-label={`Conversation actions for ${session.title}`}
            className="grid grid-cols-3 gap-1 border-t border-border-default p-1.5"
        >
          <button
            type="button"
            disabled={mutating}
            onClick={() => {
              setMenuOpen(false);
              onTogglePin();
              restoreMenuTriggerFocus();
            }}
            className="inline-flex min-h-11 min-w-0 items-center justify-center gap-1 rounded-[var(--radius-control)] px-2 text-xs font-medium text-text-secondary hover:bg-surface-hover hover:text-text-primary disabled:opacity-40"
          >
            <PinIcon filled={session.pinned} />
            {session.pinned ? "Unpin" : "Pin"}
          </button>
          <button
            type="button"
            disabled={mutating}
            onClick={() => {
              setMenuOpen(false);
              setTitle(session.title);
              setEditing(true);
            }}
            className="inline-flex min-h-11 min-w-0 items-center justify-center rounded-[var(--radius-control)] px-2 text-xs font-medium text-text-secondary hover:bg-surface-hover hover:text-text-primary disabled:opacity-40"
          >
            Rename
          </button>
          <button
            type="button"
            disabled={mutating}
            onClick={() => {
              setMenuOpen(false);
              onDelete();
            }}
            className="inline-flex min-h-11 min-w-0 items-center justify-center rounded-md px-2 text-xs font-medium text-danger hover:bg-surface-hover disabled:opacity-40"
          >
            Delete
          </button>
        </div>
      )}
    </div>
  );
}
