"use client";

import { useEffect } from "react";

import {
  InstalledModelPicker,
  type InstalledModelPickerKind,
} from "@/components/InstalledModelPicker";
import type { ModelInfo } from "@/lib/api";

type GenerationKind = Exclude<InstalledModelPickerKind, "chat">;

interface ModelPickerProps {
  kind: GenerationKind;
  models: ModelInfo[];
  selectedKey: string;
  onSelectionChange: (key: string) => void;
  loadError: string | null;
  compact?: boolean;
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

export function ModelPicker({
  kind,
  models,
  selectedKey,
  onSelectionChange,
  loadError,
  compact = false,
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
      models.find((model) => model.installed && model.key === storedKey)?.key ??
      models.find((model) => model.installed)?.key ??
      "";

    storeModel(kind, fallbackKey);
    if (selectedKey !== fallbackKey) onSelectionChange(fallbackKey);
  }, [kind, loadError, models, onSelectionChange, selectedKey]);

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
      emptyMessage={
        models.length === 0
          ? `No ${kind} models are configured in the local model registry.`
          : `No ${kind} models are installed yet. Download one in Settings to continue.`
      }
      menuPlacement="below"
    />
  );
}
