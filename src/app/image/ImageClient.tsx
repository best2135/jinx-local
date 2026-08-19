"use client";

import { useRouter } from "next/navigation";
import { ViewTransition } from "react";
import { ImageIcon } from "lucide-react";

import { IMAGE_RESOLUTIONS, useGeneration } from "@/components/GenerationProvider";
import { ModelPicker } from "@/components/ModelPicker";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import type { ModelInfo } from "@/lib/api";

interface ImageClientProps {
  models: ModelInfo[];
  modelLoadError: string | null;
}

export function ImageClient({ models, modelLoadError }: ImageClientProps) {
  const router = useRouter();
  const {
    prompt,
    setPrompt,
    model,
    setModel,
    resolution,
    setResolution,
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
  const hasSelectedInstalledModel = models.some((item) => item.installed && item.key === model);

  function animateResult() {
    if (!result) return;
    video.setSourceImage(result.imageBase64);
    video.setPrompt(result.prompt);
    router.push("/video");
  }
  const statusAnnouncement = pending
    ? "Image generation is in progress."
    : result
      ? "Image generation is complete and ready to download."
      : jobStatus === "cancelled"
        ? "Image generation was cancelled."
        : "";

  return (
    <div className="grid w-full grid-cols-1 gap-6 lg:grid-cols-12">
      <Card className="overflow-hidden lg:col-span-5">
        <CardHeader className="flex flex-row items-center justify-between border-b pb-4">
          <div>
            <p className="font-mono text-xs uppercase tracking-wide text-muted-foreground">Create</p>
            <h2 className="mt-1 font-display text-[18px] font-semibold tracking-[-0.03em]">
              Create an image
            </h2>
          </div>
          <span className="flex items-center gap-1.5 font-mono text-xs text-muted-foreground">
            <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-emerald-500" /> local
          </span>
        </CardHeader>

        <CardContent>
          <form
            name="image-generation"
            className="flex flex-col gap-5"
            onSubmit={(event) => {
              event.preventDefault();
              void generate();
            }}
          >
            <div>
              <label htmlFor="image-prompt" className="mb-2 block font-display text-sm font-semibold">
                Prompt
              </label>
              <Textarea
                id="image-prompt"
                name="prompt"
                value={prompt}
                onChange={(event) => setPrompt(event.target.value)}
                rows={4}
                placeholder="a cat riding a skateboard…"
                autoComplete="off"
                required
                className="min-h-32 text-[15px]"
              />
            </div>

            <ModelPicker
              kind="image"
              models={models}
              selectedKey={model}
              onSelectionChange={setModel}
              loadError={modelLoadError}
            />

            <div>
              <label htmlFor="image-resolution" className="mb-2 block font-display text-sm font-semibold">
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

            <div className="flex items-center gap-3">
              <Button
                type="submit"
                disabled={pending || !prompt.trim() || !hasSelectedInstalledModel || Boolean(modelLoadError)}
                className="self-start"
              >
                {pending ? "Generating…" : "Generate image"}
              </Button>
              {pending && (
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

      <section className="flex flex-col lg:col-span-7" aria-labelledby="image-preview-title">
        <Card className="flex min-h-[24rem] flex-1 flex-col overflow-hidden lg:min-h-[32rem]">
          <CardHeader className="flex flex-row items-center justify-between border-b pb-4">
            <div>
              <p className="font-mono text-xs uppercase tracking-wide text-muted-foreground">render stage</p>
              <h2 id="image-preview-title" className="mt-1 font-display text-[18px] font-semibold tracking-[-0.03em]">
                Image output
              </h2>
            </div>
            {result && <span className="rounded-full bg-muted px-2.5 py-1 font-mono text-xs text-muted-foreground">Local render</span>}
          </CardHeader>

          <p className="sr-only" role="status" aria-live="polite" aria-atomic="true">
            {statusAnnouncement}
          </p>

          <CardContent className="flex flex-1 items-center justify-center py-5" aria-busy={pending}>
            {!result && !pending && !error && (
              <div className="flex flex-col items-center gap-3 px-6 text-center text-muted-foreground">
                <span className="grid h-11 w-11 place-items-center rounded-full bg-muted">
                  <ImageIcon className="size-[22px]" />
                </span>
                <p className="max-w-sm text-sm leading-6">
                  Your image will appear here. Choose an installed model and write a prompt to begin.
                </p>
              </div>
            )}

            {pending && (
              <div aria-hidden="true" className="relative flex aspect-square w-full max-w-md items-center justify-center">
                <Skeleton className="absolute inset-0" />
                <span className="relative text-sm text-muted-foreground">Rendering locally…</span>
              </div>
            )}

            {error && !pending && (
              <div className="flex max-w-sm flex-col items-center gap-2 px-6 text-center">
                <p className="font-display text-base font-semibold">Generation stopped</p>
                <p className="text-sm leading-6 text-muted-foreground">Adjust the prompt or model, then try again.</p>
              </div>
            )}

            {jobStatus === "cancelled" && !pending && !error && !result && (
              <div className="flex max-w-sm flex-col items-center gap-2 px-6 text-center text-muted-foreground">
                <p className="font-display text-base font-semibold">Generation cancelled</p>
                <p className="text-sm leading-6">Start a new render whenever you&rsquo;re ready.</p>
              </div>
            )}

            {result && !pending && (
              <ViewTransition enter="fade-in" default="none">
                <figure className="flex w-full max-w-md flex-col gap-2 rounded-lg border p-2">
                  {/* eslint-disable-next-line @next/next/no-img-element -- base64 data URI, next/image gains nothing here */}
                  <img
                    src={`data:image/png;base64,${result.imageBase64}`}
                    alt={result.prompt}
                    className="w-full rounded-md"
                  />
                  <figcaption className="flex items-center justify-between px-1 pb-1 font-mono text-xs text-muted-foreground">
                    <span>{result.model}</span>
                    <a
                      href={`data:image/png;base64,${result.imageBase64}`}
                      download={result.filename}
                      className="font-medium text-primary underline-offset-4 hover:underline"
                    >
                      Download image
                    </a>
                  </figcaption>
                  <Button type="button" variant="outline" size="sm" onClick={animateResult} className="mx-1 mb-1 self-start">
                    Animate this image
                  </Button>
                </figure>
              </ViewTransition>
            )}
          </CardContent>
        </Card>
      </section>
    </div>
  );
}
