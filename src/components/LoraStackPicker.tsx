"use client";

import { ArrowDown, ArrowUp, Plus, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import type { ImageLoraInfo, LoraRegion, LoraSelection } from "@/lib/api";

const REGION_LABELS: Record<LoraRegion, string> = {
  global: "Full Canvas",
  left: "Left Half",
  right: "Right Half",
  top: "Top Half",
  bottom: "Bottom Half",
};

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
      {value.map((selection, index) => {
        const item = byId.get(selection.id);
        const currentRegion = selection.region ?? "global";
        return (
          <div
            key={selection.id}
            className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-card p-2.5 shadow-xs transition-colors duration-150"
          >
            <span className="min-w-0 flex-1 truncate text-sm font-medium text-foreground">
              <span className="mr-1.5 font-mono text-xs text-muted-foreground">{index + 1}.</span>
              {item?.label ?? selection.id}
            </span>
            <div className="flex items-center gap-1.5">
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
                <SelectTrigger className="h-8 w-28 text-xs font-medium">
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
              <Input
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
                className="h-8 w-16 px-2 font-mono text-xs"
              />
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
                {item.label} · {item.default_strength.toFixed(2)}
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
          Applied top to bottom. Trigger words are restored after prompt enhancement.
        </p>
      )}
    </div>
  );
}
