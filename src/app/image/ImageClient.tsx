"use client";

import { useEffect, useMemo, ViewTransition } from "react";
import { ImageIcon } from "lucide-react";

import { IMAGE_RESOLUTIONS, useGeneration } from "@/components/GenerationProvider";
import { ModelPicker } from "@/components/ModelPicker";
import { LoraStackPicker } from "@/components/LoraStackPicker";
import { NegativePromptControl } from "@/components/NegativePromptControl";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import type { JinxImageLoraInfo, JinxModelInfo } from "@/lib/jinx-client/types";
import { cn } from "@/lib/utils";

export interface ImageClientProps {
  models: JinxModelInfo[];
  modelLoadError: string | null;
  preferredModelKey: string;
  loraCatalog: JinxImageLoraInfo[];
  maxLoraStackSize: number;
  onAnimate?: () => void;
  /** Host-owned navigation for static desktop builds. */
  onNavigate?: (path: "/settings?section=models") => void;
}

type Stage = "idle" | "queued" | "generating" | "error" | "cancelled" | "ready";

function formatResolution(value: string) {
  return value === "auto" ? "auto resolution" : value.replace("x", " × ");
}

export function ImageClient({ models, modelLoadError, preferredModelKey, loraCatalog, maxLoraStackSize, onAnimate, onNavigate }: ImageClientProps) {
  const {
    prompt,
    setPrompt,
    negativePrompt,
    setNegativePrompt,
    customizeNegativePrompt,
    setCustomizeNegativePrompt,
    model,
    setModel,
    resolution,
    setResolution,
    enhance,
    setEnhance,
    loras,
    setLoras,
    pending,
    error,
    warning,
    result,
    jobStatus,
    cancelling,
    generate,
    cancel,
  } = useGeneration().image;
  const video = useGeneration().video;
  const selectedModel = models.find((item) => item.key === model);
  const hasSelectedInstalledModel = Boolean(selectedModel?.installed);

  useEffect(() => {
    const compatibleIds = new Set(
      loraCatalog.filter((item) => item.compatible_model_keys.includes(model)).map((item) => item.id),
    );
    const compatible = loras.filter((item) => compatibleIds.has(item.id));
    if (compatible.length !== loras.length) setLoras(compatible);
  }, [loraCatalog, loras, model, setLoras]);

  // A fresh `result` object arrives once per completed generation, so this
  // recomputes exactly on completion rather than every render.
  const completedAt = useMemo(
    () => (result ? new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : null),
    [result],
  );

  function animateResult() {
    if (!result) return;
    video.setSourceImage(result.imageBase64);
    video.setPrompt(result.prompt);
    onAnimate?.();
  }

  const stage: Stage =
    error && !pending
      ? "error"
      : result && !pending
        ? "ready"
        : pending
          ? jobStatus === "queued"
            ? "queued"
            : "generating"
          : jobStatus === "cancelled"
            ? "cancelled"
            : "idle";

  const stageLabel: Record<Stage, string | null> = {
    idle: null,
    queued: "queued",
    generating: "generating…",
    error: "error",
    cancelled: "cancelled",
    ready: "ready",
  };

  const statusAnnouncement =
    stage === "queued"
      ? "Image generation is queued."
      : stage === "generating"
        ? "Image generation is in progress."
        : stage === "ready"
          ? "Image generation is complete and ready to download."
          : stage === "cancelled"
            ? "Image generation was cancelled."
            : "";

  const dataUri = result?.objectUrl ?? (result ? `data:image/png;base64,${result.imageBase64}` : null);

  return (
    <div className="flex w-full flex-1 flex-col gap-6 lg:flex-row lg:items-stretch">
      <aside className="flex w-full shrink-0 flex-col gap-5 border-b border-border pb-6 lg:w-[380px] lg:border-r lg:border-b-0 lg:pr-6 lg:pb-0">
        <h2 className="font-display text-lg font-semibold tracking-[-0.02em]">Create</h2>

        <form
          name="image-generation"
          className="flex flex-col gap-5"
          onSubmit={(event) => {
            event.preventDefault();
            void generate();
          }}
        >
          <div>
            <label htmlFor="image-prompt" className="mb-2 block text-sm font-semibold">
              Prompt
            </label>
            <Textarea
              id="image-prompt"
              name="prompt"
              value={prompt}
              onChange={(event) => setPrompt(event.target.value)}
              rows={5}
              placeholder="a cat riding a skateboard…"
              autoComplete="off"
              required
              className="min-h-36 text-[15px]"
            />
          </div>

          <NegativePromptControl
            id="image-negative-prompt"
            supported={Boolean(selectedModel?.negative_prompt_supported)}
            modelLabel={selectedModel?.label ?? "This model"}
            defaultValue={selectedModel?.default_negative_prompt ?? null}
            customized={customizeNegativePrompt}
            onCustomizedChange={setCustomizeNegativePrompt}
            value={negativePrompt}
            onValueChange={setNegativePrompt}
            placeholder="blurry, low quality, bad anatomy, artifacts…"
          />


          <div className="grid grid-cols-2 gap-3">
            <div className="col-span-2">
              <label className="mb-1.5 block font-mono text-xs uppercase tracking-wide text-muted-foreground">
                Model
              </label>
              <ModelPicker
                kind="image"
                models={models}
                selectedKey={model}
                preferredKey={preferredModelKey}
                onSelectionChange={setModel}
                loadError={modelLoadError}
                onManage={onNavigate ? () => onNavigate("/settings?section=models") : undefined}
              />
            </div>

            <div className="col-span-2 sm:col-span-1">
              <label htmlFor="image-resolution" className="mb-1.5 block font-mono text-xs uppercase tracking-wide text-muted-foreground">
                Resolution
              </label>
              <Select value={resolution} onValueChange={setResolution}>
                <SelectTrigger id="image-resolution" className="w-full text-[15px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {IMAGE_RESOLUTIONS.map((option) => (
                    <SelectItem key={option.value} value={option.value}>
                      {option.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            {/* Future settings (seed, steps, sampler, guidance, aspect ratio) tile into
                this same grid as additional col-span-1 cells. */}
          </div>

          <label className="flex items-center justify-between gap-4 rounded-lg border px-3 py-3 text-sm">
            <span>
              <span className="block font-medium">Enhance prompt</span>
              <span className="block text-xs text-muted-foreground">
                Rewrites your prompt with the local model before rendering. Turn off to send it exactly as written.
              </span>
            </span>
            <Switch checked={enhance} onCheckedChange={setEnhance} aria-label="Enhance prompt before generating" />
          </label>

          <div className="space-y-2 rounded-lg border p-3">
            <div>
              <p className="text-sm font-medium">LoRA stack</p>
              <p className="text-xs text-muted-foreground">Optional character, style, or concept adapters for this render.</p>
            </div>
            <LoraStackPicker
              catalog={loraCatalog}
              modelKey={model}
              value={loras}
              onChange={setLoras}
              maxStackSize={maxLoraStackSize}
            />
          </div>

          <div className="flex flex-col gap-2 pt-1">
            <Button
              type="submit"
              size="lg"
              disabled={pending || !prompt.trim() || !hasSelectedInstalledModel || Boolean(modelLoadError)}
              className="w-full text-[15px] font-semibold"
            >
              {pending ? "Generating…" : "Generate image"}
            </Button>
            {pending && (
              <Button type="button" variant="outline" onClick={() => void cancel()} disabled={cancelling}>
                {cancelling ? "Cancelling…" : "Cancel"}
              </Button>
            )}
          </div>
        </form>

        {error && (
          <p role="alert" className="border-t pt-4 text-sm text-destructive">
            {error}
          </p>
        )}
        {!error && warning && (
          <p role="status" className="border-t pt-4 text-sm text-muted-foreground">
            {warning}
          </p>
        )}
      </aside>

      <section className="flex min-h-[26rem] flex-1 flex-col gap-3 lg:min-h-0" aria-labelledby="image-output-heading">
        <div className="flex items-center justify-between gap-3">
          <h2 id="image-output-heading" className="font-mono text-xs uppercase tracking-wide text-muted-foreground">
            Output
          </h2>
          {stageLabel[stage] && (
            <span
              className={cn(
                "inline-flex items-center gap-1.5 font-mono text-xs",
                stage === "error" ? "text-destructive" : "text-muted-foreground",
              )}
            >
              <span
                aria-hidden
                className={cn(
                  "size-1.5 rounded-full",
                  stage === "ready" ? "bg-emerald-500" : stage === "error" ? "bg-destructive" : "bg-muted-foreground/60",
                  (stage === "queued" || stage === "generating") && "animate-pulse",
                )}
              />
              {stageLabel[stage]}
            </span>
          )}
        </div>

        <p className="sr-only" role="status" aria-live="polite" aria-atomic="true">
          {statusAnnouncement}
        </p>

        <div
          className="relative flex flex-1 flex-col items-center justify-center overflow-hidden rounded-2xl bg-muted/40 p-6"
          aria-busy={pending}
        >
          {stage === "idle" && (
            <div className="flex flex-col items-center gap-3 px-6 text-center text-muted-foreground">
              <span className="grid size-14 place-items-center rounded-2xl border border-dashed border-border">
                <ImageIcon className="size-6" />
              </span>
              <div className="max-w-sm space-y-1">
                <p className="text-sm font-medium text-foreground">Nothing rendered yet</p>
                <p className="text-sm leading-6">Write a prompt, pick a model, and generate to see it here.</p>
              </div>
            </div>
          )}

          {(stage === "queued" || stage === "generating") && (
            <div aria-hidden="true" className="flex w-full max-w-md flex-col items-center gap-3">
              <div className="relative aspect-square w-full overflow-hidden rounded-xl">
                <Skeleton className="absolute inset-0" />
              </div>
              <p className="font-mono text-xs uppercase tracking-wide text-muted-foreground">
                {stage === "queued" ? "queued…" : "rendering locally…"}
              </p>
            </div>
          )}

          {stage === "error" && (
            <div className="flex max-w-sm flex-col items-center gap-2 px-6 text-center">
              <p className="font-display text-base font-semibold">Generation stopped</p>
              <p className="text-sm leading-6 text-muted-foreground">Adjust the prompt or model, then try again.</p>
            </div>
          )}

          {stage === "cancelled" && (
            <div className="flex max-w-sm flex-col items-center gap-2 px-6 text-center text-muted-foreground">
              <p className="font-display text-base font-semibold text-foreground">Generation cancelled</p>
              <p className="text-sm leading-6">Start a new render whenever you&rsquo;re ready.</p>
            </div>
          )}

          {stage === "ready" && result && dataUri && (
            <ViewTransition enter="fade-in" default="none">
              <div className="flex h-full w-full flex-col items-center justify-center gap-4">
                {/* eslint-disable-next-line @next/next/no-img-element -- client-owned object URL, next/image gains nothing here */}
                <img
                  src={dataUri}
                  alt={result.prompt}
                  className="max-h-[58vh] w-auto max-w-full rounded-xl object-contain shadow-sm"
                />
                <div className="flex w-full max-w-2xl flex-wrap items-start justify-between gap-3 border-t border-border/70 pt-3">
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm text-foreground">{result.prompt}</p>
                    <p className="font-mono text-xs text-muted-foreground">
                      {result.model} · {formatResolution(resolution)}
                      {completedAt ? ` · ${completedAt}` : ""}
                    </p>
                  </div>
                  <div className="flex shrink-0 flex-wrap items-center gap-2">
                    <Button asChild variant="outline" size="sm">
                      <a href={dataUri} target="_blank" rel="noopener noreferrer">
                        Open
                      </a>
                    </Button>
                    <Button asChild variant="outline" size="sm">
                      <a href={dataUri} download={result.filename}>
                        Save
                      </a>
                    </Button>
                    <Button type="button" variant="outline" size="sm" onClick={() => void generate()} disabled={pending}>
                      Regenerate
                    </Button>
                    {onAnimate ? (
                      <Button type="button" variant="outline" size="sm" onClick={animateResult}>
                        Animate
                      </Button>
                    ) : null}
                  </div>
                </div>
              </div>
            </ViewTransition>
          )}
        </div>
      </section>
    </div>
  );
}

// Compatibility export for the route-level wrapper and the future desktop
// React entry point.
export const ImageWorkspace = ImageClient;
