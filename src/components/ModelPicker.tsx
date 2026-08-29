"use client";

import { useEffect } from "react";

import {
  InstalledModelPicker,
  type InstalledModelPickerKind,
} from "@/components/InstalledModelPicker";
import type { JinxModelInfo as ModelInfo } from "@/lib/jinx-client/types";

type GenerationKind = Exclude<InstalledModelPickerKind, "chat">;

interface ModelPickerProps {
  kind: GenerationKind;
  models: ModelInfo[];
  selectedKey: string;
  preferredKey?: string;
  onSelectionChange: (key: string) => void;
  loadError: string | null;
  compact?: boolean;
  onManage?: () => void;
}

const MODEL_SELECTION_STORAGE_VERSION = "v1";

function storageKey(kind: GenerationKind) {
  return `jinx:generation-model:${MODEL_SELECTION_STORAGE_VERSION}:${kind}`;
}

function readStoredModel(kind: GenerationKind) {
  try {
    return window.localStorage.getItem(storageKey(kind)) ?? "";
  } catch {
    return "";
  }
}

function storeModel(kind: GenerationKind, key: string) {
  try {
    if (key) window.localStorage.setItem(storageKey(kind), key);
    else window.localStorage.removeItem(storageKey(kind));
  } catch {
    // Model selection still works when storage is blocked or unavailable.
  }
}

/**
 * The video registry's labels are technical and verbose (e.g. "Wan 2.2 14B
 * T2V + Lightning (4-step, fast)") — image/chat model labels are already
 * short enough for InstalledModelPicker's default hf.co-path shortener.
 * Drops the trailing "(...)" detail block, then folds the remaining
 * capability/variant words into a short "Base · Tag · Tag" form. Full
 * detail stays available via the trigger/option `title` tooltip.
 */
function shortVideoLabel(model: ModelInfo) {
  const label = model.label || model.key;
  const tags: string[] = [];
  if (/hybrid/i.test(label)) tags.push("Hybrid");
  else if (/\bi2v\b|image-to-video/i.test(label)) tags.push("I2V");
  if (/lightning/i.test(label)) tags.push("Lightning");
  // Strip the trailing "(...)" detail block and the descriptor words captured
  // as tags above, so they don't end up duplicated in both the base and tags
  // (e.g. base "... Hybrid" plus a "· Hybrid" tag).
  const base = label
    .replace(/\s*\([^)]*\)\s*$/, "")
    .replace(/\s*\+\s*Lightning\b/i, "")
    .replace(/\bHybrid\b/i, "")
    .replace(/\b[TI]2V\b/i, "")
    .replace(/\s{2,}/g, " ")
    .trim();
  return tags.length ? `${base} · ${tags.join(" · ")}` : base;
}

export function ModelPicker({
  kind,
  models,
  selectedKey,
  preferredKey = "",
  onSelectionChange,
  loadError,
  compact = false,
  onManage,
}: ModelPickerProps) {
  useEffect(() => {
    if (loadError) return;

    const selectedIsInstalled = models.some((model) => model.installed && model.key === selectedKey);
    if (selectedIsInstalled) {
      storeModel(kind, selectedKey);
      return;
    }

    const storedKey = readStoredModel(kind);
    const fallbackKey =
      models.find((model) => model.installed && model.key === preferredKey)?.key ??
      models.find((model) => model.installed && model.key === storedKey)?.key ??
      models.find((model) => model.installed)?.key ??
      "";

    storeModel(kind, fallbackKey);
    if (selectedKey !== fallbackKey) onSelectionChange(fallbackKey);
  }, [kind, loadError, models, onSelectionChange, preferredKey, selectedKey]);

  return (
    <InstalledModelPicker
      kind={kind}
      models={models}
      selectedKey={selectedKey}
      onSelectionChange={(key) => {
        storeModel(kind, key);
        onSelectionChange(key);
      }}
      helperText={
        models.find((model) => model.installed && model.key === selectedKey)?.hint ??
        `Choose an installed ${kind} model.`
      }
      loadError={loadError}
      compact={compact}
      shortLabel={kind === "video" ? shortVideoLabel : undefined}
      emptyMessage={
        models.length === 0
          ? `No ${kind} models are configured in the local model registry.`
          : `No ${kind} models are installed yet. Download one in Settings to continue.`
      }
      menuPlacement="auto"
      onManage={onManage}
    />
  );
}
