"use client";

import { ArrowDown, ArrowUp, Plus, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import type {
  JinxImageLoraInfo as ImageLoraInfo,
  JinxLoraSelection as LoraSelection,
} from "@/lib/jinx-client/types";

type LoraRegion = NonNullable<LoraSelection["region"]>;
import { cn } from "@/lib/utils";

const REGION_LABELS: Record<LoraRegion, string> = {
  global: "Whole image",
  left: "Left half",
  right: "Right half",
  top: "Top half",
  bottom: "Bottom half",
};

function RegionPreview({ region }: { region: LoraRegion }) {
  return (
    <span
      aria-hidden
      className="relative size-9 shrink-0 overflow-hidden rounded-md border bg-background"
    >
      <span
        className={cn(
          "absolute bg-foreground",
          region === "global" && "inset-1",
          region === "left" && "inset-y-0 left-0 w-1/2",
          region === "right" && "inset-y-0 right-0 w-1/2",
          region === "top" && "inset-x-0 top-0 h-1/2",
          region === "bottom" && "inset-x-0 bottom-0 h-1/2",
        )}
      />
    </span>
  );
}

export function LoraStackPicker({
  catalog,
  modelKey,
  value,
  onChange,
  maxStackSize = 4,
  compact = false,
}: {
  catalog: ImageLoraInfo[];
  modelKey: string;
  value: LoraSelection[];
  onChange: (next: LoraSelection[]) => void;
  maxStackSize?: number;
  compact?: boolean;
}) {
  const compatible = catalog.filter(
    (item) => item.installed && item.compatible_model_keys.includes(modelKey),
  );
  const selectedIds = new Set(value.map((item) => item.id));
  const available = compatible.filter((item) => !selectedIds.has(item.id));
  const byId = new Map(catalog.map((item) => [item.id, item]));

  function add(id: string) {
    const item = byId.get(id);
    if (!item || value.length >= maxStackSize) return;
    onChange([...value, { id, strength: item.default_strength, region: "global" }]);
  }

  function move(index: number, direction: -1 | 1) {
    const target = index + direction;
    if (target < 0 || target >= value.length) return;
    const next = [...value];
    [next[index], next[target]] = [next[target], next[index]];
    onChange(next);
  }

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between text-xs text-muted-foreground">
        <span>{value.length ? `${value.length} active` : "No LoRAs selected"}</span>
        <span className="font-mono">{value.length}/{maxStackSize}</span>
      </div>
      {value.map((selection, index) => {
        const item = byId.get(selection.id);
        const currentRegion = selection.region ?? "global";
        return (
          <div
            key={selection.id}
            className="rounded-lg border border-border bg-card p-2.5 shadow-xs transition-colors duration-150"
          >
            <div className="flex items-start gap-2.5">
              <RegionPreview region={currentRegion} />
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-medium text-foreground">
                  <span className="mr-1.5 font-mono text-xs text-muted-foreground">{index + 1}.</span>
                  {item?.label ?? selection.id}
                </p>
                <p className="mt-0.5 truncate text-[11px] text-muted-foreground">
                  {item?.family.toUpperCase() ?? "LoRA"}
                  {item?.trigger_words.length
                    ? ` · ${item.trigger_words.length} trigger${item.trigger_words.length === 1 ? "" : "s"} ready`
                    : " · no trigger words configured"}
                </p>
              </div>
              {!compact && (
                <div className="flex items-center text-muted-foreground">
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    disabled={index === 0}
                    onClick={() => move(index, -1)}
                    aria-label={`Move ${item?.label ?? "LoRA"} up`}
                    className="h-8 w-8 text-muted-foreground hover:text-foreground"
                  >
                    <ArrowUp className="size-3.5" />
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    disabled={index === value.length - 1}
                    onClick={() => move(index, 1)}
                    aria-label={`Move ${item?.label ?? "LoRA"} down`}
                    className="h-8 w-8 text-muted-foreground hover:text-foreground"
                  >
                    <ArrowDown className="size-3.5" />
                  </Button>
                </div>
              )}
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                onClick={() => onChange(value.filter((current) => current.id !== selection.id))}
                aria-label={`Remove ${item?.label ?? "LoRA"}`}
                className="h-8 w-8 text-muted-foreground hover:text-destructive"
              >
                <X className="size-3.5" />
              </Button>
            </div>

            <div className="mt-2.5 grid grid-cols-[minmax(0,1fr)_5.5rem] gap-2">
              <div>
                <label className="mb-1 block text-[11px] font-medium text-muted-foreground">
                  Apply to
                </label>
                <Select
                  value={currentRegion}
                  onValueChange={(region) => {
                    onChange(
                      value.map((current) =>
                        current.id === selection.id ? { ...current, region: region as LoraRegion } : current,
                      ),
                    );
                  }}
                >
                  <SelectTrigger className="h-8 w-full text-xs font-medium">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="global">{REGION_LABELS.global}</SelectItem>
                    <SelectItem value="left">{REGION_LABELS.left}</SelectItem>
                    <SelectItem value="right">{REGION_LABELS.right}</SelectItem>
                    <SelectItem value="top">{REGION_LABELS.top}</SelectItem>
                    <SelectItem value="bottom">{REGION_LABELS.bottom}</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div>
                <label htmlFor={`lora-strength-${selection.id}`} className="mb-1 block text-[11px] font-medium text-muted-foreground">
                  Strength
                </label>
                <Input
                  id={`lora-strength-${selection.id}`}
                  type="number"
                  min={-2}
                  max={2}
                  step={0.05}
                  value={selection.strength}
                  aria-label={`${item?.label ?? selection.id} strength`}
                  onChange={(event) => {
                    const strength = Number(event.target.value);
                    if (!Number.isFinite(strength)) return;
                    onChange(
                      value.map((current) => (current.id === selection.id ? { ...current, strength } : current)),
                    );
                  }}
                  className="h-8 px-2 font-mono text-xs"
                />
              </div>
            </div>
          </div>
        );
      })}



      {value.length < maxStackSize && available.length > 0 && (
        <Select onValueChange={add}>
          <SelectTrigger className="w-full">
            <Plus className="size-4" />
            <SelectValue placeholder="Add a compatible LoRA" />
          </SelectTrigger>
          <SelectContent>
            {available.map((item) => (
              <SelectItem key={item.id} value={item.id}>
                {item.label} · {item.family.toUpperCase()} · {item.default_strength.toFixed(2)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )}

      {compatible.length === 0 && (
        <p className="text-xs text-muted-foreground">
          No configured LoRAs are compatible with this model.
        </p>
      )}
      {value.length > 0 && (
        <p className="text-xs text-muted-foreground">
          Whole-image entries load globally. Half-image entries use native masked hooks with no overlap.
        </p>
      )}
    </div>
  );
}
