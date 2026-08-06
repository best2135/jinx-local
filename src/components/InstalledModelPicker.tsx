"use client";

import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";

import type { ModelInfo } from "@/lib/api";

export type InstalledModelPickerKind = "chat" | "image" | "video";

interface InstalledModelPickerProps {
  kind: InstalledModelPickerKind;
  models: ModelInfo[];
  selectedKey: string;
  onSelectionChange: (key: string) => void;
  helperText: string;
  loadError: string | null;
  emptyMessage?: string;
  selectionError?: string | null;
  loading?: boolean;
  updating?: boolean;
  disabled?: boolean;
  menuPlacement?: "above" | "below";
}

function ManageModelsLink({ compact = false }: { compact?: boolean }) {
  return (
    <Link
      href="/settings#models"
      className={
        compact
          ? "action-target inline-flex shrink-0 items-center rounded-md text-xs font-medium whitespace-nowrap text-ink-2 underline-offset-4 hover:text-ink hover:underline"
          : "action-target inline-flex shrink-0 items-center rounded-md text-sm font-medium whitespace-nowrap text-accent-ink underline-offset-4 hover:underline"
      }
    >
      {compact ? "manage in Settings" : "manage models"}
    </Link>
  );
}

function SearchIcon() {
  return (
    <svg aria-hidden width="16" height="16" viewBox="0 0 24 24" fill="none">
      <circle cx="11" cy="11" r="6.5" stroke="currentColor" strokeWidth="1.8" />
      <path d="m16 16 4.25 4.25" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
    </svg>
  );
}

function ChevronDownIcon({ open }: { open: boolean }) {
  return (
    <svg
      aria-hidden
      width="16"
      height="16"
      viewBox="0 0 24 24"
      fill="none"
      className={open ? "rotate-180" : ""}
    >
      <path d="m7 9 5 5 5-5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function CheckIcon() {
  return (
    <svg aria-hidden width="16" height="16" viewBox="0 0 24 24" fill="none">
      <path d="m5 12.5 4.25 4.25L19 7" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function shortModelLabel(model: ModelInfo) {
  const raw = model.label || model.key;
  const withoutHost = raw.replace(/^hf\.co\//, "");
  const slash = withoutHost.lastIndexOf("/");
  return slash >= 0 ? withoutHost.slice(slash + 1) : withoutHost;
}

function kindLabel(kind: InstalledModelPickerKind) {
  return kind === "chat" ? "chat" : kind;
}

export function InstalledModelPicker({
  kind,
  models,
  selectedKey,
  onSelectionChange,
  helperText,
  loadError,
  emptyMessage,
  selectionError = null,
  loading = false,
  updating = false,
  disabled = false,
  menuPlacement = "above",
}: InstalledModelPickerProps) {
  const id = useId();
  const controlId = `${kind}-model-${id}`;
  const menuId = `${controlId}-menu`;
  const helperId = `${controlId}-help`;
  const pickerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const installedModels = models.filter((model) => model.installed);
  const selectedModel = installedModels.find((model) => model.key === selectedKey) ?? null;
  const selectedUnavailable = Boolean(selectedKey) && selectedModel === null;
  const normalizedQuery = query.trim().toLocaleLowerCase();
  const filteredModels = installedModels.filter((model) => {
    if (!normalizedQuery) return true;
    return [model.label, model.key, model.hint ?? ""].some((value) => value.toLocaleLowerCase().includes(normalizedQuery));
  });
  const label = kindLabel(kind);
  const resolvedEmptyMessage = emptyMessage ?? `No ${label} models installed.`;
  const menuPositionClass =
    menuPlacement === "below"
      ? "top-full rounded-t-none rounded-b-[var(--radius-input)] border-t-0"
      : "bottom-full rounded-b-none rounded-t-[var(--radius-input)] border-b-0";
  const triggerOpenClass =
    menuPlacement === "below"
      ? "rounded-t-full rounded-b-none border-rule"
      : "rounded-t-none rounded-b-full border-rule";
  const visibleStatus = selectionError
    ? selectionError
    : selectedUnavailable
      ? `This ${label} model is not installed. Choose another model to continue.`
      : updating
        ? `saving this ${label} model…`
        : null;

  useEffect(() => {
    if (!open) return;

    const closeOnOutsidePointer = (event: PointerEvent) => {
      const target = event.target;
      if (target instanceof Node && !pickerRef.current?.contains(target)) setOpen(false);
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      requestAnimationFrame(() => triggerRef.current?.focus());
    };

    document.addEventListener("pointerdown", closeOnOutsidePointer);
    document.addEventListener("keydown", closeOnEscape);
    requestAnimationFrame(() => searchRef.current?.focus());

    return () => {
      document.removeEventListener("pointerdown", closeOnOutsidePointer);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [open]);

  useEffect(() => {
    if ((!disabled && !updating) || !open) return;
    const frame = requestAnimationFrame(() => setOpen(false));
    return () => cancelAnimationFrame(frame);
  }, [disabled, open, updating]);

  function toggleOpen() {
    if (disabled || updating) return;
    setQuery("");
    setOpen((current) => !current);
  }

  function chooseModel(model: ModelInfo) {
    setOpen(false);
    setQuery("");
    onSelectionChange(model.key);
    requestAnimationFrame(() => triggerRef.current?.focus());
  }

  return (
    <div ref={pickerRef} className="studio-model-picker relative flex min-w-0 flex-col gap-1.5">
      <label htmlFor={controlId} className="sr-only">
        {label} model
      </label>

      {loading ? (
        <div role="status" aria-live="polite" className="field-control flex items-center text-sm text-ink-2">
          loading models…
        </div>
      ) : loadError ? (
        <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
          <p role="alert" className="min-h-11 min-w-0 flex-1 rounded-full border border-accent-ink/40 px-4 py-2.5 text-sm text-accent-ink">
            {loadError}
          </p>
          <ManageModelsLink />
        </div>
      ) : installedModels.length === 0 ? (
        <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
          <p role="status" className="min-h-11 min-w-0 flex-1 rounded-full border border-rule px-4 py-2.5 text-sm text-ink-2">
            {resolvedEmptyMessage}
          </p>
          <ManageModelsLink />
        </div>
      ) : (
        <>
          {open && (
            <div
              id={menuId}
              role="listbox"
              aria-label={`Installed ${label} models`}
              className={`studio-model-picker__menu absolute ${menuPositionClass} right-0 z-30 w-full overflow-hidden border border-rule bg-paper-2 shadow-md`}
            >
              <div className="flex items-center gap-2 border-b border-rule px-3 focus-within:ring-1 focus-within:ring-inset focus-within:ring-accent-ink">
                <span className="shrink-0 text-ink-2">
                  <SearchIcon />
                </span>
                <input
                  ref={searchRef}
                  type="search"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder="Find model…"
                  aria-label={`Find installed ${label} model`}
                  autoComplete="off"
                  className="h-12 min-w-0 flex-1 border-0 bg-transparent px-0 text-sm text-ink outline-none placeholder:text-ink-2 focus-visible:!outline-none"
                />
              </div>

              <div className="max-h-56 overflow-y-auto p-1.5">
                {filteredModels.length > 0 ? (
                  filteredModels.map((model) => {
                    const selected = model.key === selectedKey;
                    return (
                      <button
                        key={model.key}
                        type="button"
                        role="option"
                        aria-selected={selected}
                        title={model.label}
                        onClick={() => chooseModel(model)}
                        onKeyDown={(event) => {
                          if (event.key === "Enter" || event.key === " ") {
                            event.preventDefault();
                            chooseModel(model);
                          }
                        }}
                        className="studio-model-picker__option flex min-h-11 w-full min-w-0 items-center gap-3 rounded-md px-3 py-2 text-left text-sm text-ink transition-colors hover:bg-paper hover:text-ink focus-visible:bg-paper"
                      >
                        <span className="min-w-0 flex-1 truncate font-mono">{shortModelLabel(model)}</span>
                        {selected && (
                          <span className="shrink-0 text-ink-2">
                            <CheckIcon />
                          </span>
                        )}
                      </button>
                    );
                  })
                ) : (
                  <p role="status" className="px-3 py-4 text-sm text-ink-2">
                    No installed models match.
                  </p>
                )}
              </div>

              <div className="flex items-center justify-between gap-3 border-t border-rule px-3 py-2.5">
                <span className="mono-label">{installedModels.length} installed</span>
                <ManageModelsLink compact />
              </div>
            </div>
          )}

          <button
            ref={triggerRef}
            id={controlId}
            type="button"
            aria-haspopup="listbox"
            aria-expanded={open}
            aria-controls={menuId}
            aria-describedby={helperId}
            aria-busy={updating}
            aria-label={selectedModel ? `${label} model: ${shortModelLabel(selectedModel)}` : `Choose ${label} model`}
            disabled={disabled || updating}
            onClick={toggleOpen}
            onKeyDown={(event) => {
              if (event.key === "ArrowDown" || event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                setOpen(true);
              }
            }}
            title={selectedModel?.label}
            className={`studio-model-picker__trigger flex min-h-11 min-w-0 w-full items-center justify-between gap-2 border border-transparent bg-paper-2 px-3.5 py-2 text-left text-sm text-ink transition-[background-color,box-shadow] duration-[var(--dur-short)] ease-[var(--ease-out)] hover:bg-paper-2/80 focus-visible:outline-2 focus-visible:outline-accent-ink focus-visible:outline-offset-2 ${open ? `${triggerOpenClass} shadow-md` : "rounded-full"}`}
          >
            <span className="min-w-0 flex-1 truncate font-mono">
              {selectedModel ? shortModelLabel(selectedModel) : `choose a ${label} model`}
            </span>
            <span className="shrink-0 text-ink-2">
              <ChevronDownIcon open={open} />
            </span>
          </button>

          <p
            id={helperId}
            role={selectionError || selectedUnavailable ? "alert" : updating ? "status" : undefined}
            className={
              visibleStatus
                ? `min-h-5 min-w-0 text-[13px] leading-5 ${selectionError || selectedUnavailable ? "text-accent-ink" : "text-ink-2"}`
                : "sr-only"
            }
          >
            {visibleStatus ?? helperText}
          </p>
        </>
      )}
    </div>
  );
}
