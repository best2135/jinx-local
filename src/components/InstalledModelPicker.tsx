"use client";

import { useEffect, useId, useState } from "react";
import { ChevronDown } from "lucide-react";

import type { JinxModelInfo as ModelInfo } from "@/lib/jinx-client/types";
import { Button } from "@/components/ui/button";
import {
  Command,
  CommandEmpty,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { cn } from "@/lib/utils";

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
  /** Host-owned navigation for static desktop builds. */
  onManage?: () => void;
  /** Overrides the default hf.co-path-based shortening (e.g. video's verbose
   * registry labels need their own rule) — the full label is still always
   * available via the trigger's `title` and each option's `title`. */
  shortLabel?: (model: ModelInfo) => string;
}

function ManageModelsLink({ compact = false, onManage }: { compact?: boolean; onManage?: () => void }) {
  const className = cn(
    "shrink-0 font-medium whitespace-nowrap underline-offset-4 hover:underline",
    compact ? "text-xs text-muted-foreground hover:text-foreground" : "text-sm text-primary",
  );
  if (onManage) {
    return (
      <button type="button" onClick={onManage} className={className}>
        {compact ? "manage in Settings" : "manage models"}
      </button>
    );
  }
  return (
    <a href="/settings?section=models" className={className}>
      {compact ? "manage in Settings" : "manage models"}
    </a>
  );
}

function shortModelLabel(model: ModelInfo) {
  const raw = model.label || model.key;
  const withoutHost = raw.replace(/^hf\.co\//, "");
  const slash = withoutHost.lastIndexOf("/");
  const leaf = slash >= 0 ? withoutHost.slice(slash + 1) : withoutHost;
  const cleaned = leaf
    .replace(/\.(?:gguf|safetensors?)$/i, "")
    .replace(/(?:[-_:])?(?:q[2-8](?:_[kmxs]+)?|f(?:p|)16|bf16).*$/i, "")
    .replace(/[-_](?:gguf|it|instruct|abliterated|uncensored)\b/gi, " ")
    .replace(/([a-z])(?=\d)/gi, "$1 ")
    .replace(/[:/_-]+/g, " ")
    .replace(/\s{2,}/g, " ")
    .trim();

  const words = cleaned.split(/\s+/).filter(Boolean);
  return words
    .map((word) => {
      if (/^(?:\d+(?:\.\d+)?b|qwen|llama|gemma|mistral|phi|deepseek)$/i.test(word)) {
        return word.length <= 4 ? word.toUpperCase() : `${word[0].toUpperCase()}${word.slice(1).toLowerCase()}`;
      }
      return word[0] && word[0] === word[0].toLowerCase() ? `${word[0].toUpperCase()}${word.slice(1)}` : word;
    })
    .join(" ") || leaf;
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
  shortLabel = shortModelLabel,
  onManage,
}: InstalledModelPickerProps) {
  const id = useId();
  const controlId = `${kind}-model-${id}`;
  const helperId = `${controlId}-help`;
  const [open, setOpen] = useState(false);
  const installedModels = models.filter((model) => model.installed);
  const selectedModel = installedModels.find((model) => model.key === selectedKey) ?? null;
  const selectedUnavailable = Boolean(selectedKey) && selectedModel === null;
  const label = kindLabel(kind);
  const resolvedEmptyMessage = emptyMessage ?? `No ${label} models installed.`;
  const visibleStatus = selectionError
    ? selectionError
    : selectedUnavailable
      ? `This ${label} model is not installed. Choose another model to continue.`
      : updating
        ? `saving this ${label} model…`
        : null;

  useEffect(() => {
    if ((!disabled && !updating) || !open) return;
    const frame = requestAnimationFrame(() => setOpen(false));
    return () => cancelAnimationFrame(frame);
  }, [disabled, open, updating]);

  function chooseModel(model: ModelInfo) {
    setOpen(false);
    onSelectionChange(model.key);
  }

  const side = menuPlacement === "below" ? "bottom" : menuPlacement === "above" ? "top" : "bottom";

  return (
    <div className={cn("relative flex min-w-0 flex-col", compact ? "gap-0" : "gap-1.5")}>
      <label htmlFor={controlId} className="sr-only">
        {label} model
      </label>

      {loading ? (
        <div role="status" aria-live="polite" className="flex min-h-9 items-center text-sm text-muted-foreground">
          loading models…
        </div>
      ) : loadError ? (
        <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
          <div className="flex min-w-0 flex-1 items-center gap-2 py-1.5">
            <span aria-hidden className="size-1.5 shrink-0 rounded-full bg-destructive" />
            <p role="alert" className="min-w-0 truncate text-sm text-destructive" title={loadError}>
              {loadError}
            </p>
          </div>
          <ManageModelsLink compact onManage={onManage} />
        </div>
      ) : installedModels.length === 0 ? (
        <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
          <div className="flex min-w-0 flex-1 items-center gap-2 py-1.5">
            <span aria-hidden className="size-1.5 shrink-0 rounded-full bg-muted-foreground/50" />
            <p role="status" className="min-w-0 truncate text-sm text-muted-foreground" title={resolvedEmptyMessage}>
              {resolvedEmptyMessage}
            </p>
          </div>
          <ManageModelsLink compact onManage={onManage} />
        </div>
      ) : (
        <>
          <Popover open={open} onOpenChange={(next) => !(disabled || updating) && setOpen(next)}>
            <PopoverTrigger asChild>
              <Button
                id={controlId}
                type="button"
                variant={compact ? "ghost" : "outline"}
                aria-describedby={helperId}
                aria-busy={updating}
                aria-label={selectedModel ? `${label} model: ${shortLabel(selectedModel)}` : `Choose ${label} model`}
                disabled={disabled || updating}
                title={selectedModel?.label}
                className={cn(
                  "min-w-0 w-full cursor-pointer justify-between gap-2 rounded-lg font-normal transition-colors",
                  compact && "rounded-lg border-transparent bg-transparent px-2 text-[13px] shadow-none hover:bg-muted/70 focus-visible:bg-muted/70",
                )}
              >
                <span className="min-w-0 flex-1 truncate text-left">
                  {selectedModel ? shortLabel(selectedModel) : `choose a ${label} model`}
                </span>
                <ChevronDown className={cn("shrink-0 text-muted-foreground transition-transform", open && "rotate-180")} />
              </Button>
            </PopoverTrigger>
            <PopoverContent
              side={side}
              align="start"
              className={cn("flex flex-col gap-0 p-0", compact ? "w-80" : "w-[22rem]")}
            >
              <Command>
                <CommandInput placeholder="Find model…" aria-label={`Find installed ${label} model`} />
                <CommandList className="max-h-56 px-1 pt-1">
                  <CommandEmpty>No installed models match.</CommandEmpty>
                  {installedModels.map((model) => (
                    <CommandItem
                      key={model.key}
                      value={model.label || model.key}
                      keywords={[model.key, model.hint ?? ""].filter(Boolean)}
                      data-checked={model.key === selectedKey}
                      title={model.label}
                      onSelect={() => chooseModel(model)}
                    >
                      <span className="min-w-0 flex-1 truncate">{shortLabel(model)}</span>
                    </CommandItem>
                  ))}
                </CommandList>
              </Command>
              <div className="flex items-center justify-between gap-3 border-t border-border px-3 py-2.5">
                <span className="font-mono text-xs text-muted-foreground">{installedModels.length} installed</span>
                <ManageModelsLink compact onManage={onManage} />
              </div>
            </PopoverContent>
          </Popover>

          <p
            id={helperId}
            role={selectionError || selectedUnavailable ? "alert" : updating ? "status" : undefined}
            className={
              visibleStatus
                ? cn("min-h-5 min-w-0 text-[13px] leading-5", selectionError || selectedUnavailable ? "text-destructive" : "text-muted-foreground")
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
