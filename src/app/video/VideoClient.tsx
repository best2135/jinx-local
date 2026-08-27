"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { Video as VideoIcon } from "lucide-react";

import { ProgressBar } from "@/components/ProgressBar";
import { useGeneration } from "@/components/GenerationProvider";
import { ModelPicker } from "@/components/ModelPicker";
import { NegativePromptControl } from "@/components/NegativePromptControl";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import type { ModelInfo } from "@/lib/api";
import { cn } from "@/lib/utils";

const MIN_CLIPS = 2;
const MAX_CLIPS = 6;

// wan22_i2v (+ its lightning variant) is a dedicated image-to-video expert
// pair; wan22_ti2v_5b is a single hybrid model that does both text-to-video
// and image-to-video (see api/video_models.py's _workflow_5b) — both accept
// a source image, unlike a plain wan22_t2v checkpoint which would ignore it.
function acceptsSourceImage(modelType: string | null): boolean {
  return modelType === "wan22_i2v" || modelType === "wan22_ti2v_5b";
}

type Stage = "idle" | "queued" | "preparing" | "generating" | "stitching" | "error" | "cancelled" | "done";

/**
 * Maps the real job status/statusText the backend already reports onto the
 * stages a video render actually goes through. There's no distinct "loading
 * model" signal from ComfyUI today — "preparing"/"generating"/"stitching"
 * are the genuine phases api/video_models.py reports via status_text
 * ("enhancing prompt…", "clip N/M", "joining clips…").
 */
function deriveStage(params: {
  submitting: boolean;
  jobStatus: string | null;
  statusText: string | null;
  error: string | null;
}): Stage {
  const { submitting, jobStatus, statusText, error } = params;
  if (error) return "error";
  if (jobStatus === "done") return "done";
  if (jobStatus === "cancelled" || jobStatus === "interrupted") return "cancelled";
  if (submitting || jobStatus === "queued") return "queued";
  if (jobStatus === "running") {
    if (statusText?.includes("enhancing")) return "preparing";
    if (statusText?.includes("joining")) return "stitching";
    return "generating";
  }
  return "idle";
}

interface VideoClientProps {
  models: ModelInfo[];
  modelLoadError: string | null;
  preferredModelKey: string;
}

export function VideoClient({ models, modelLoadError, preferredModelKey }: VideoClientProps) {
  const {
    prompt,
    setPrompt,
    negativePrompt,
    setNegativePrompt,
    customizeNegativePrompt,
    setCustomizeNegativePrompt,
    model,
    setModel,
    sourceImageBase64,
    setSourceImage,
    numClips,
    setNumClips,
    enhance,
    setEnhance,
    submitting,
    error,
    warning,
    jobId,
    jobStatus,
    statusText,
    progress,
    cancelling,
    generate,
    generateChain,
    cancel,
  } = useGeneration().video;
  const [joinClips, setJoinClips] = useState(false);

  const rendering = jobStatus === "queued" || jobStatus === "running";
  const selectedModel = models.find((item) => item.key === model);
  const hasSelectedInstalledModel = Boolean(selectedModel?.installed);
  const selectedModelType = selectedModel?.type ?? null;
  const needsImageToVideoModel = !joinClips && Boolean(sourceImageBase64) && !acceptsSourceImage(selectedModelType);
  const installedI2VModel = models.some((item) => item.installed && item.type === "wan22_i2v");
  const installedT2VModel = models.some((item) => item.installed && item.type === "wan22_t2v");
  const chainNotReady = joinClips && !(installedI2VModel && (Boolean(sourceImageBase64) || installedT2VModel));

  // When a new source image arrives (e.g. from "Animate this image" on
  // /image), steer the picker toward an installed i2v-capable model — a
  // plain t2v checkpoint would just ignore the image (see video_models.py).
  useEffect(() => {
    if (!sourceImageBase64) return;
    if (acceptsSourceImage(models.find((item) => item.key === model)?.type ?? null)) return;
    const i2vModel = models.find((item) => item.installed && acceptsSourceImage(item.type));
    if (i2vModel && i2vModel.key !== model) setModel(i2vModel.key);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only re-steer when a fresh image arrives, not on every model change
  }, [sourceImageBase64]);

  // jobStatus resets away from "done" whenever a new job starts, so keying
  // on it alone recomputes exactly once per completion.
  const completedAt = useMemo(
    () => (jobStatus === "done" ? new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : null),
    [jobStatus],
  );

  function submit() {
    void (joinClips ? generateChain() : generate());
  }

  const stage = deriveStage({ submitting, jobStatus, statusText, error });

  const stageLabel: Record<Stage, string | null> = {
    idle: null,
    queued: "queued",
    preparing: "preparing…",
    generating: statusText && /^clip \d+\/\d+$/.test(statusText) ? statusText : "generating…",
    stitching: "stitching…",
    error: "error",
    cancelled: "stopped",
    done: "ready",
  };

  const statusAnnouncement =
    stage === "queued"
      ? "Video generation is queued."
      : stage === "preparing" || stage === "generating" || stage === "stitching"
        ? "Video generation is in progress."
        : stage === "done"
          ? "Video generation is complete and ready to play or download."
          : stage === "cancelled"
            ? "Video generation was cancelled."
            : "";

  const resultUrl = jobId ? `/api/video/result/${jobId}` : null;
  const resolvedModelLabel = models.find((item) => item.key === model)?.label ?? model;

  return (
    <div className="flex w-full flex-1 flex-col gap-6 lg:flex-row lg:items-stretch">
      <aside className="flex w-full shrink-0 flex-col gap-5 border-b border-border pb-6 lg:w-[380px] lg:border-r lg:border-b-0 lg:pr-6 lg:pb-0">
        <h2 className="font-display text-lg font-semibold tracking-[-0.02em]">Create</h2>

        <form
          name="video-generation"
          className="flex flex-col gap-5"
          onSubmit={(event) => {
            event.preventDefault();
            submit();
          }}
        >
          {sourceImageBase64 && (
            <div className="flex items-center gap-3">
              {/* eslint-disable-next-line @next/next/no-img-element -- base64 data URI, next/image gains nothing here */}
              <img
                src={`data:image/png;base64,${sourceImageBase64}`}
                alt="Source image to animate"
                className="h-14 w-14 shrink-0 rounded-lg border object-cover"
              />
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium">Animating this image</p>
                <p className="truncate text-xs text-muted-foreground">The video model will pick up motion from this frame.</p>
              </div>
              <Button type="button" variant="outline" size="sm" onClick={() => setSourceImage(null)} className="shrink-0">
                Remove
              </Button>
            </div>
          )}

          {needsImageToVideoModel && (
            <div role="alert" className="flex min-w-0 items-start gap-2 py-1 text-sm text-destructive">
              <span aria-hidden className="mt-1.5 size-1.5 shrink-0 rounded-full bg-destructive" />
              <p className="min-w-0 flex-1">Install an image-to-video model to animate this image.</p>
              <Link href="/settings?section=models" className="shrink-0 text-xs font-medium underline underline-offset-4 hover:text-foreground">
                Manage models
              </Link>
            </div>
          )}

          <div>
            <label htmlFor="video-prompt" className="mb-2 block text-sm font-semibold">
              Prompt
            </label>
            <Textarea
              id="video-prompt"
              name="prompt"
              value={prompt}
              onChange={(event) => setPrompt(event.target.value)}
              rows={5}
              placeholder="a cat skateboarding down a hallway…"
              autoComplete="off"
              required
              className="min-h-36 text-[15px]"
            />
          </div>

          <NegativePromptControl
            id="video-negative-prompt"
            supported={Boolean(selectedModel?.negative_prompt_supported)}
            modelLabel={selectedModel?.label ?? "This model"}
            defaultValue={selectedModel?.default_negative_prompt ?? null}
            customized={customizeNegativePrompt}
            onCustomizedChange={setCustomizeNegativePrompt}
            value={negativePrompt}
            onValueChange={setNegativePrompt}
            placeholder="blurry, distorted, jitter, static, low quality…"
          />

          <div className="flex flex-col gap-1.5">
            <label className="flex items-center gap-2.5 text-sm font-medium">
              <Checkbox checked={joinClips} onCheckedChange={(checked) => setJoinClips(checked === true)} />
              Join several short clips into one longer video
            </label>
            <p className="text-xs leading-relaxed text-muted-foreground">
              Renders {numClips} short clips back to back, each continuing from the last frame of the one before, then
              joins them — faster and more coherent than one long render.
            </p>
            {joinClips && (
              <div className="flex items-center gap-3 pt-1">
                <label htmlFor="video-num-clips" className="text-xs font-medium text-muted-foreground">
                  Clips
                </label>
                <Input
                  id="video-num-clips"
                  type="number"
                  min={MIN_CLIPS}
                  max={MAX_CLIPS}
                  value={numClips}
                  onChange={(event) =>
                    setNumClips(Math.min(MAX_CLIPS, Math.max(MIN_CLIPS, Number(event.target.value) || MIN_CLIPS)))
                  }
                  className="w-20 text-[15px]"
                />
              </div>
            )}
          </div>

          {chainNotReady && (
            <div role="alert" className="flex min-w-0 items-start gap-2 py-1 text-sm text-destructive">
              <span aria-hidden className="mt-1.5 size-1.5 shrink-0 rounded-full bg-destructive" />
              <p className="min-w-0 flex-1">Install the Wan 2.2 video models to join clips.</p>
              <Link href="/settings?section=models" className="shrink-0 text-xs font-medium underline underline-offset-4 hover:text-foreground">
                Manage models
              </Link>
            </div>
          )}

          {!joinClips && (
            <div>
              <label className="mb-1.5 block font-mono text-xs uppercase tracking-wide text-muted-foreground">
                Model
              </label>
              <ModelPicker
                kind="video"
                models={models}
                selectedKey={model}
                preferredKey={preferredModelKey}
                onSelectionChange={setModel}
                loadError={modelLoadError}
              />
            </div>
          )}

          <label className="flex items-center justify-between gap-4 rounded-lg border px-3 py-3 text-sm">
            <span>
              <span className="block font-medium">Enhance prompt</span>
              <span className="block text-xs text-muted-foreground">
                Rewrites your prompt with the local model before rendering. Turn off to send it exactly as written.
              </span>
            </span>
            <Switch checked={enhance} onCheckedChange={setEnhance} aria-label="Enhance prompt before generating" />
          </label>

          <div className="flex flex-col gap-2 pt-1">
            <Button
              type="submit"
              size="lg"
              disabled={
                submitting ||
                rendering ||
                !prompt.trim() ||
                (joinClips ? chainNotReady : !hasSelectedInstalledModel || needsImageToVideoModel) ||
                Boolean(modelLoadError)
              }
              className="w-full text-[15px] font-semibold"
            >
              {submitting ? "Starting…" : rendering ? "Rendering…" : joinClips ? "Generate joined video" : "Generate video"}
            </Button>
            {rendering && (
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

      <section className="flex min-h-[26rem] flex-1 flex-col gap-3 lg:min-h-0" aria-labelledby="video-output-heading">
        <div className="flex items-center justify-between gap-3">
          <h2 id="video-output-heading" className="font-mono text-xs uppercase tracking-wide text-muted-foreground">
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
                  stage === "done" ? "bg-emerald-500" : stage === "error" ? "bg-destructive" : "bg-muted-foreground/60",
                  (stage === "queued" || stage === "preparing" || stage === "generating" || stage === "stitching") &&
                    "animate-pulse",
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
          aria-busy={submitting || rendering}
        >
          {stage === "idle" && (
            <div className="flex flex-col items-center gap-3 px-6 text-center text-muted-foreground">
              <span className="grid size-14 place-items-center rounded-2xl border border-dashed border-border">
                <VideoIcon className="size-6" />
              </span>
              <div className="max-w-sm space-y-1">
                <p className="text-sm font-medium text-foreground">Nothing rendered yet</p>
                <p className="text-sm leading-6">
                  Choose an installed model and start a render. It continues in the background if you leave this page.
                </p>
              </div>
            </div>
          )}

          {(stage === "queued" || stage === "preparing" || stage === "generating" || stage === "stitching") && (
            <div className="flex w-full max-w-md flex-col items-center gap-4">
              <div
                aria-hidden="true"
                className="flex aspect-video w-full animate-pulse items-center justify-center rounded-xl bg-background/40 text-sm text-muted-foreground"
              >
                {stageLabel[stage]}
              </div>
              <div className="w-full space-y-2">
                <ProgressBar progress={progress} label="Video render progress" />
                <p className="text-center text-sm leading-6 text-muted-foreground">
                  Video generation runs locally in the background. You can leave this page and check back later.
                </p>
              </div>
            </div>
          )}

          {stage === "error" && (
            <div className="flex max-w-sm flex-col items-center gap-2 px-6 text-center">
              <p className="font-display text-base font-semibold">Video generation failed</p>
              <p className="text-sm leading-6 text-muted-foreground">{error}</p>
            </div>
          )}

          {stage === "cancelled" && (
            <div className="flex max-w-sm flex-col items-center gap-2 px-6 text-center text-muted-foreground">
              <p className="font-display text-base font-semibold text-foreground">Generation cancelled</p>
              <p className="text-sm leading-6">Start a new render whenever you&rsquo;re ready.</p>
            </div>
          )}

          {stage === "done" && resultUrl && (
            <div className="flex h-full w-full flex-col items-center justify-center gap-4">
              <video src={resultUrl} controls className="max-h-[58vh] w-auto max-w-full rounded-xl shadow-sm" aria-label="Generated video" />
              <div className="flex w-full max-w-2xl flex-wrap items-start justify-between gap-3 border-t border-border/70 pt-3">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm text-foreground">{prompt}</p>
                  <p className="font-mono text-xs text-muted-foreground">
                    {resolvedModelLabel}
                    {joinClips ? ` · ${numClips} clips joined` : ""}
                    {completedAt ? ` · ${completedAt}` : ""}
                  </p>
                </div>
                <div className="flex shrink-0 flex-wrap items-center gap-2">
                  <Button asChild variant="outline" size="sm">
                    <a href={resultUrl} target="_blank" rel="noopener noreferrer">
                      Open
                    </a>
                  </Button>
                  <Button asChild variant="outline" size="sm">
                    <a href={resultUrl} download={`jinx-video-${jobId}.mp4`}>
                      Save
                    </a>
                  </Button>
                  <Button type="button" variant="outline" size="sm" onClick={submit} disabled={submitting || rendering}>
                    Regenerate
                  </Button>
                </div>
              </div>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
