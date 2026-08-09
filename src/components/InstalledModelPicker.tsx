"use client";

import Link from "next/link";
import { createPortal } from "react-dom";
import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";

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
  compact?: boolean;
  menuPlacement?: "above" | "below" | "auto";
}

interface MenuPosition {
  left: number;
  width: number;
  maxHeight: number;
  top?: number;
  bottom?: number;
}

function ManageModelsLink({ compact = false, label }: { compact?: boolean; label?: string }) {
  return (
    <Link
      href="/settings#models"
      className={
        compact
          ? "action-target inline-flex shrink-0 items-center rounded-md text-xs font-medium whitespace-nowrap text-ink-2 underline-offset-4 hover:text-ink hover:underline"
          : "action-target inline-flex shrink-0 items-center rounded-md text-sm font-medium whitespace-nowrap text-accent-ink underline-offset-4 hover:underline"
      }
    >
      {label ?? (compact ? "manage in Settings" : "manage models")}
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
  compact = false,
  menuPlacement = "above",
}: InstalledModelPickerProps) {
  const id = useId();
  const controlId = `${kind}-model-${id}`;
  const menuId = `${controlId}-menu`;
  const helperId = `${controlId}-help`;
  const pickerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [menuPosition, setMenuPosition] = useState<MenuPosition | null>(null);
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
  const visibleStatus = selectionError
    ? selectionError
    : selectedUnavailable
      ? `This ${label} model is not installed. Choose another model to continue.`
      : updating
        ? `saving this ${label} model…`
        : null;

  const updateMenuPosition = useCallback(() => {
    const trigger = triggerRef.current;
    if (!trigger || typeof window === "undefined") return;

    const rect = trigger.getBoundingClientRect();
    const viewportPadding = 8;
    const width = Math.min(
      compact ? 320 : Math.max(rect.width, 288),
      window.innerWidth - viewportPadding * 2,
    );
    const left = Math.max(
      viewportPadding,
      Math.min(rect.right - width, window.innerWidth - width - viewportPadding),
    );
    const spaceBelow = Math.max(0, window.innerHeight - rect.bottom - viewportPadding - 4);
    const spaceAbove = Math.max(0, rect.top - viewportPadding - 4);
    const placement =
      menuPlacement === "auto"
        ? spaceBelow >= 300 || spaceBelow >= spaceAbove
          ? "below"
          : "above"
        : menuPlacement;

    setMenuPosition({
      left,
      width,
      maxHeight: Math.max(160, placement === "above" ? spaceAbove : spaceBelow),
      ...(placement === "above"
        ? { bottom: Math.max(viewportPadding, window.innerHeight - rect.top + 4) }
        : { top: Math.min(window.innerHeight - viewportPadding, rect.bottom + 4) }),
    });
  }, [compact, menuPlacement]);

  useEffect(() => {
    if (!open) return;

    const closeOnOutsidePointer = (event: PointerEvent) => {
      const target = event.target;
      if (
        target instanceof Node &&
        !pickerRef.current?.contains(target) &&
        !menuRef.current?.contains(target)
      ) {
        setOpen(false);
      }
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      requestAnimationFrame(() => triggerRef.current?.focus());
    };

    document.addEventListener("pointerdown", closeOnOutsidePointer);
    document.addEventListener("keydown", closeOnEscape);

    return () => {
      document.removeEventListener("pointerdown", closeOnOutsidePointer);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [open]);

  useLayoutEffect(() => {
    if (!open) return;

    updateMenuPosition();
    const update = () => updateMenuPosition();
    window.addEventListener("resize", update);
    window.addEventListener("scroll", update, true);
    window.visualViewport?.addEventListener("resize", update);
    window.visualViewport?.addEventListener("scroll", update);
    const focusFrame = requestAnimationFrame(() => searchRef.current?.focus());

    return () => {
      cancelAnimationFrame(focusFrame);
      window.removeEventListener("resize", update);
      window.removeEventListener("scroll", update, true);
      window.visualViewport?.removeEventListener("resize", update);
      window.visualViewport?.removeEventListener("scroll", update);
    };
  }, [open, updateMenuPosition]);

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

  const menu = open && menuPosition && typeof document !== "undefined" ? (
    <div
      ref={menuRef}
      id={menuId}
      role="listbox"
      aria-label={`Installed ${label} models`}
      className={`app-model-picker__menu fixed z-[60] ${compact ? "w-[min(20rem,calc(100vw-1rem))]" : "w-[min(22rem,calc(100vw-1rem))]"} overflow-hidden rounded-xl border border-rule bg-paper-2 shadow-md`}
      style={{
        left: menuPosition.left,
        width: menuPosition.width,
        maxHeight: menuPosition.maxHeight,
        ...(menuPosition.top !== undefined ? { top: menuPosition.top } : { bottom: menuPosition.bottom }),
      }}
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
          className="h-11 min-w-0 flex-1 border-0 bg-transparent px-0 text-sm text-ink outline-none placeholder:text-ink-2 focus-visible:!outline-none"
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
                className="app-model-picker__option flex min-h-10 w-full min-w-0 items-center gap-3 rounded-lg px-3 py-2 text-left text-sm text-ink transition-colors hover:bg-paper hover:text-ink focus-visible:bg-paper"
              >
                <span className="min-w-0 flex-1 truncate">{shortModelLabel(model)}</span>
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
  ) : null;

  return (
    <div ref={pickerRef} className={`app-model-picker relative flex min-w-0 flex-col ${compact ? "gap-0" : "gap-1.5"}`}>
      <label htmlFor={controlId} className="sr-only">
        {label} model
      </label>

      {loading ? (
        <div role="status" aria-live="polite" className="field-control flex items-center text-sm text-ink-2">
          loading models…
        </div>
      ) : loadError ? (
        <div className={compact ? "flex min-w-0 items-center gap-2" : "flex min-w-0 flex-wrap items-center justify-between gap-2"}>
          <p
            role="alert"
            aria-label={loadError}
            title={loadError}
            className={
              compact
                ? "min-w-0 flex-1 truncate rounded-lg border border-accent-ink/40 px-2.5 py-1.5 text-xs leading-4 text-accent-ink"
                : "min-h-11 min-w-0 flex-1 rounded-xl border border-accent-ink/40 px-4 py-2.5 text-sm leading-5 text-accent-ink"
            }
          >
            {compact ? "model service unavailable" : loadError}
          </p>
          <ManageModelsLink compact={compact} label={compact ? "settings" : undefined} />
        </div>
      ) : installedModels.length === 0 ? (
        <div className={compact ? "flex min-w-0 items-center gap-2" : "flex min-w-0 flex-wrap items-center justify-between gap-2"}>
          <p
            role="status"
            aria-label={resolvedEmptyMessage}
            title={resolvedEmptyMessage}
            className={
              compact
                ? "min-w-0 flex-1 truncate rounded-lg border border-rule px-2.5 py-1.5 text-xs leading-4 text-ink-2"
                : "min-h-11 min-w-0 flex-1 rounded-xl border border-rule px-4 py-2.5 text-sm leading-5 text-ink-2"
            }
          >
            {compact ? "no models installed" : resolvedEmptyMessage}
          </p>
          <ManageModelsLink compact={compact} label={compact ? "settings" : undefined} />
        </div>
      ) : (
        <>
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
            className={`app-model-picker__trigger flex min-w-0 w-full items-center justify-between gap-2 border text-left text-ink transition-[background-color,border-color,box-shadow] duration-[var(--dur-short)] ease-[var(--ease-out)] hover:bg-paper-2/80 focus-visible:outline-2 focus-visible:outline-accent-ink focus-visible:outline-offset-2 ${compact ? "min-h-9 rounded-xl border-transparent bg-transparent px-2 py-1 text-[13px]" : "min-h-11 rounded-full border-transparent bg-paper-2 px-3.5 py-2 text-sm"} ${open ? "border-ink bg-paper shadow-sm" : ""}`}
          >
            <span className="min-w-0 flex-1 truncate">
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
      {menu && createPortal(menu, document.body)}
    </div>
  );
}
