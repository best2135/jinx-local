"use client";

import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";

interface NegativePromptControlProps {
  id: string;
  supported: boolean;
  modelLabel: string;
  defaultValue: string | null;
  customized: boolean;
  onCustomizedChange: (value: boolean) => void;
  value: string;
  onValueChange: (value: string) => void;
  placeholder: string;
}

export function NegativePromptControl({
  id,
  supported,
  modelLabel,
  defaultValue,
  customized,
  onCustomizedChange,
  value,
  onValueChange,
  placeholder,
}: NegativePromptControlProps) {
  if (!supported) {
    return (
      <div className="rounded-lg border border-dashed px-3 py-2.5">
        <p className="text-sm font-medium">Negative prompt</p>
        <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
          {modelLabel} does not use negative-prompt conditioning, so no negative text will be sent.
        </p>
      </div>
    );
  }

  return (
    <div className="rounded-lg border p-3">
      <div className="flex items-start justify-between gap-4">
        <div>
          <label htmlFor={`${id}-customize`} className="text-sm font-medium">
            Custom negative prompt
          </label>
          <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
            {customized ? "Your text replaces the model default." : "Using the model’s recommended default."}
          </p>
        </div>
        <Switch
          id={`${id}-customize`}
          checked={customized}
          onCheckedChange={onCustomizedChange}
          aria-label="Use a custom negative prompt"
        />
      </div>

      {customized ? (
        <div className="mt-3">
          <label htmlFor={id} className="sr-only">
            Negative prompt
          </label>
          <Textarea
            id={id}
            name="negative_prompt"
            value={value}
            onChange={(event) => onValueChange(event.target.value)}
            rows={3}
            placeholder={placeholder}
            autoComplete="off"
            className="min-h-24 text-xs"
          />
          <p className="mt-1.5 text-xs text-muted-foreground">
            Leave this empty to deliberately disable negative conditioning for this render.
          </p>
        </div>
      ) : (
        <p className="mt-2 line-clamp-2 rounded-md bg-muted px-2.5 py-2 font-mono text-[11px] leading-relaxed text-muted-foreground">
          {defaultValue || "Model default"}
        </p>
      )}
    </div>
  );
}
