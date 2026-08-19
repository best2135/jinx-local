"use client";

import { useEffect, useState } from "react";
import { Video as VideoIcon } from "lucide-react";

import { useGeneration } from "@/components/GenerationProvider";
import { ModelPicker } from "@/components/ModelPicker";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { ModelInfo } from "@/lib/api";

const MIN_CLIPS = 2;
const MAX_CLIPS = 6;

// wan22_i2v (+ its lightning variant) is a dedicated image-to-video expert
// pair; wan22_ti2v_5b is a single hybrid model that does both text-to-video
// and image-to-video (see api/video_models.py's _workflow_5b) — both accept
// a source image, unlike a plain wan22_t2v checkpoint which would ignore it.
function acceptsSourceImage(modelType: string | null): boolean {
  return modelType === "wan22_i2v" || modelType === "wan22_ti2v_5b";
}

interface VideoClientProps {
  models: ModelInfo[];
  modelLoadError: string | null;
}

export function VideoClient({ models, modelLoadError }: VideoClientProps) {
  const {
    prompt,
    setPrompt,
    model,
    setModel,
    sourceImageBase64,
    setSourceImage,
    numClips,
    setNumClips,
    submitting,
    error,
    warning,
    jobId,
    jobStatus,
    statusText,
    cancelling,
    generate,
    generateChain,
    cancel,
  } = useGeneration().video;
  const [joinClips, setJoinClips] = useState(false);

  const rendering = jobStatus === "queued" || jobStatus === "running";
  const hasSelectedInstalledModel = models.some((item) => item.installed && item.key === model);
  const selectedModelType = models.find((item) => item.key === model)?.type ?? null;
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
  const statusAnnouncement = submitting
    ? "Starting local video generation."
    : jobStatus === "queued"
      ? "Video generation is queued."
      : jobStatus === "running"
        ? "Video generation is in progress."
        : jobStatus === "done"
          ? "Video generation is complete and ready to play or download."
          : jobStatus === "cancelled"
            ? "Video generation was cancelled."
            : "";

  return (
    <div className="grid w-full grid-cols-1 gap-6 lg:grid-cols-12">
      <Card className="overflow-hidden lg:col-span-5">
        <CardHeader className="flex flex-row items-center justify-between border-b pb-4">
          <div>
            <p className="font-mono text-xs uppercase tracking-wide text-muted-foreground">Create</p>
            <h2 className="mt-1 font-display text-[18px] font-semibold tracking-[-0.03em]">
              Create a video
            </h2>
          </div>
          <span className="flex items-center gap-1.5 font-mono text-xs text-muted-foreground">
            <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-emerald-500" /> local
          </span>
        </CardHeader>

        <CardContent>
          <form
            name="video-generation"
            className="flex flex-col gap-5"
            onSubmit={(event) => {
              event.preventDefault();
              void (joinClips ? generateChain() : generate());
            }}
          >
            {sourceImageBase64 && (
              <div className="flex items-center gap-3 rounded-lg border p-2">
                {/* eslint-disable-next-line @next/next/no-img-element -- base64 data URI, next/image gains nothing here */}
                <img
                  src={`data:image/png;base64,${sourceImageBase64}`}
                  alt="Source image to animate"
                  className="h-16 w-16 shrink-0 rounded-md object-cover"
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
              <p role="alert" className="rounded-full border border-destructive/40 px-4 py-2.5 text-sm text-destructive">
                Pick an installed image-to-video model (e.g. Wan 2.2 image-to-video) to animate this image — a
                text-to-video model would just ignore it.
              </p>
            )}

            <div>
              <label htmlFor="video-prompt" className="mb-2 block font-display text-sm font-semibold">
                Prompt
              </label>
              <Textarea
                id="video-prompt"
                name="prompt"
                value={prompt}
                onChange={(event) => setPrompt(event.target.value)}
                rows={4}
                placeholder="a cat skateboarding down a hallway…"
                autoComplete="off"
                required
                className="min-h-32 text-[15px]"
              />
            </div>

            <div className="flex flex-col gap-2 rounded-lg border p-3">
              <label className="flex items-center gap-2 text-sm font-medium">
                <Checkbox
                  checked={joinClips}
                  onCheckedChange={(checked) => setJoinClips(checked === true)}
                />
                Join several short clips into one longer video
              </label>
              <p className="text-xs text-muted-foreground">
                Renders {numClips} short clips back to back, each continuing from the last frame of the one before, then
                joins them — faster and more coherent than one long render.
              </p>
              {joinClips && (
                <div className="flex items-center gap-3">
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
              <p role="alert" className="rounded-full border border-destructive/40 px-4 py-2.5 text-sm text-destructive">
                Joining clips needs the Wan 2.2 image-to-video model installed (and the text-to-video model too, unless
                you&rsquo;re starting from an existing image) — download them in Settings first.
              </p>
            )}

            {!joinClips && (
              <ModelPicker
                kind="video"
                models={models}
                selectedKey={model}
                onSelectionChange={setModel}
                loadError={modelLoadError}
              />
            )}

            <div className="flex items-center gap-3">
              <Button
                type="submit"
                disabled={
                  submitting ||
                  rendering ||
                  !prompt.trim() ||
                  (joinClips ? chainNotReady : !hasSelectedInstalledModel || needsImageToVideoModel) ||
                  Boolean(modelLoadError)
                }
                className="self-start"
              >
                {submitting ? "Starting…" : rendering ? "Rendering…" : joinClips ? "Generate joined video" : "Generate video"}
              </Button>
              {rendering && (
                <Button type="button" variant="outline" size="sm" onClick={() => void cancel()} disabled={cancelling} className="self-start">
                  {cancelling ? "Cancelling…" : "Cancel"}
                </Button>
              )}
            </div>
          </form>

          {error && (
            <p role="alert" className="mt-4 border-t pt-4 text-sm text-destructive">
              {error}
            </p>
          )}
          {!error && warning && (
            <p role="status" className="mt-4 border-t pt-4 text-sm text-muted-foreground">
              {warning}
            </p>
          )}
        </CardContent>
      </Card>

      <section className="flex flex-col lg:col-span-7" aria-labelledby="video-preview-title">
        <Card className="flex min-h-[24rem] flex-1 flex-col overflow-hidden lg:min-h-[32rem]">
          <CardHeader className="flex flex-row items-center justify-between border-b pb-4">
            <div>
              <p className="font-mono text-xs uppercase tracking-wide text-muted-foreground">render stage</p>
              <h2 id="video-preview-title" className="mt-1 font-display text-[18px] font-semibold tracking-[-0.03em]">
                Video output
              </h2>
            </div>
            {(submitting || jobStatus) && (
              <span className="rounded-full bg-muted px-2.5 py-1 font-mono text-xs text-muted-foreground">
                {submitting ? "Starting" : jobStatus === "done" ? "Ready" : jobStatus}
              </span>
            )}
          </CardHeader>

          <p className="sr-only" role="status" aria-live="polite" aria-atomic="true">
            {statusAnnouncement}
          </p>

          <CardContent className="flex flex-1 items-center justify-center py-5" aria-busy={submitting || rendering}>
            {!jobId && !submitting && !rendering && !error && (
              <div className="flex flex-col items-center gap-3 px-6 text-center text-muted-foreground">
                <span className="grid h-11 w-11 place-items-center rounded-full bg-muted">
                  <VideoIcon className="size-[22px]" />
                </span>
                <p className="max-w-sm text-sm leading-6">
                  Choose an installed model and start a render. It continues in the background if you leave this page.
                </p>
              </div>
            )}

            {(submitting || rendering) && (
              <div className="flex flex-col items-center gap-3 px-6 text-center text-muted-foreground">
                <div
                  aria-hidden="true"
                  className="flex aspect-video w-full max-w-md animate-pulse items-center justify-center rounded-lg bg-muted text-sm"
                >
                  {submitting
                    ? "Starting…"
                    : jobStatus === "queued"
                      ? "Queued…"
                      : (statusText ?? "Rendering…")}
                </div>
                <p className="max-w-md text-sm leading-6">
                  Video generation runs locally in the background. You can leave this page and check back later.
                </p>
              </div>
            )}

            {error && !submitting && !rendering && (
              <div className="flex max-w-sm flex-col items-center gap-2 px-6 text-center">
                <p className="font-display text-base font-semibold text-destructive">Video generation failed</p>
                <p className="text-sm leading-6 text-muted-foreground">{error}</p>
              </div>
            )}

            {jobStatus === "cancelled" && !submitting && !rendering && (
              <div className="flex max-w-sm flex-col items-center gap-2 px-6 text-center text-muted-foreground">
                <p className="font-display text-base font-semibold">Generation cancelled</p>
                <p className="text-sm leading-6">Start a new render whenever you&rsquo;re ready.</p>
              </div>
            )}

            {jobStatus === "done" && jobId && (
              <figure className="flex w-full max-w-md flex-col gap-2 rounded-lg border p-2">
                <video
                  src={`/api/video/result/${jobId}`}
                  controls
                  className="w-full rounded-md"
                  aria-label="Generated video"
                />
                <figcaption className="flex items-center justify-between px-1 pb-1 font-mono text-xs text-muted-foreground">
                  <span>Local render</span>
                  <a
                    href={`/api/video/result/${jobId}`}
                    download={`jinx-video-${jobId}.mp4`}
                    className="font-medium text-primary underline-offset-4 hover:underline"
                  >
                    Download video
                  </a>
                </figcaption>
              </figure>
            )}
          </CardContent>
        </Card>
      </section>
    </div>
  );
}
