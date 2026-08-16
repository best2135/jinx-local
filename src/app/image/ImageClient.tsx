"use client";

import { useRouter } from "next/navigation";
import { ViewTransition } from "react";

import { IMAGE_RESOLUTIONS, useGeneration } from "@/components/GenerationProvider";
import { ModelPicker } from "@/components/ModelPicker";
import type { ModelInfo } from "@/lib/api";

function PreviewIcon() {
  return (
    <svg aria-hidden width="26" height="26" viewBox="0 0 24 24" fill="none">
      <rect x="3.5" y="4.5" width="17" height="15" rx="3" stroke="currentColor" strokeWidth="1.4" />
      <circle cx="9" cy="10" r="1.6" stroke="currentColor" strokeWidth="1.4" />
      <path
        d="m5 17 4.5-4.5a2 2 0 0 1 2.6-.1L14 14l2-2a2 2 0 0 1 2.7.1L20.5 14"
        stroke="currentColor"
        strokeWidth="1.4"
        strokeLinejoin="round"
        strokeLinecap="round"
      />
    </svg>
  );
}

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
    <div className="app-workbench app-workbench--image grid w-full grid-cols-1 gap-6 lg:grid-cols-12">
      <section className="app-panel app-panel--controls card overflow-hidden lg:col-span-5" aria-labelledby="image-controls-title">
        <div className="app-control-header flex items-center justify-between border-b border-rule px-5 py-4">
          <div>
            <p className="eyebrow">Create</p>
            <h2 id="image-controls-title" className="mt-1 font-display text-[18px] font-semibold tracking-[-0.03em]">
              Create an image
            </h2>
          </div>
          <span className="app-runtime-tag mono-label"><span aria-hidden className="app-runtime-dot" /> local</span>
        </div>

        <form
          name="image-generation"
          className="flex flex-col gap-5 p-5"
          onSubmit={(event) => {
            event.preventDefault();
            void generate();
          }}
        >
          <div>
            <label htmlFor="image-prompt" className="mb-2 block font-display text-sm font-semibold">
              Prompt
            </label>
            <textarea
              id="image-prompt"
              name="prompt"
              value={prompt}
              onChange={(event) => setPrompt(event.target.value)}
              rows={4}
              placeholder="a cat riding a skateboard…"
              autoComplete="off"
              required
              className="field-control min-h-32 text-[15px]"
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
            <select
              id="image-resolution"
              name="resolution"
              value={resolution}
              onChange={(event) => setResolution(event.target.value)}
              className="field-control text-[15px]"
            >
              {IMAGE_RESOLUTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>

          <div className="flex items-center gap-3">
            <button
              type="submit"
              disabled={pending || !prompt.trim() || !hasSelectedInstalledModel || Boolean(modelLoadError)}
              className="btn btn--accent self-start"
            >
              {pending ? "Generating…" : "Generate image"}
            </button>
            {pending && (
              <button
                type="button"
                onClick={() => void cancel()}
                disabled={cancelling}
                className="btn btn--outline btn--sm self-start"
              >
                {cancelling ? "Cancelling…" : "Cancel"}
              </button>
            )}
          </div>
        </form>

        {error && (
          <p role="alert" className="border-t border-rule px-5 py-2.5 text-sm text-accent-ink">
            {error}
          </p>
        )}
        {!error && warning && (
          <p role="status" className="border-t border-rule px-5 py-2.5 text-sm text-ink-2">
            {warning}
          </p>
        )}
      </section>

      <section className="app-panel app-panel--preview flex flex-col lg:col-span-7" aria-labelledby="image-preview-title">
        <div className="card flex min-h-[24rem] flex-1 flex-col overflow-hidden lg:min-h-[32rem]">
          <div className="app-stage-header flex items-center justify-between border-b border-rule px-5 py-4">
            <div>
              <p className="eyebrow">render stage</p>
              <h2 id="image-preview-title" className="mt-1 font-display text-[18px] font-semibold tracking-[-0.03em]">
                Image output
              </h2>
            </div>
            {result && <span className="mono-label rounded-full bg-paper-2 px-2.5 py-1">Local render</span>}
          </div>

          <p className="sr-only" role="status" aria-live="polite" aria-atomic="true">
            {statusAnnouncement}
          </p>

          <div className="flex flex-1 items-center justify-center p-5" aria-busy={pending}>
            {!result && !pending && !error && (
              <div className="flex flex-col items-center gap-3 px-6 text-center text-ink-2">
                <span className="grid h-11 w-11 place-items-center rounded-full bg-paper-2">
                  <PreviewIcon />
                </span>
                <p className="max-w-sm text-sm leading-6">
                  Your image will appear here. Choose an installed model and write a prompt to begin.
                </p>
              </div>
            )}

            {pending && (
              <div
                aria-hidden="true"
                className="flex aspect-square w-full max-w-md animate-pulse items-center justify-center rounded-lg bg-paper-2 text-sm text-ink-2"
              >
                Rendering locally…
              </div>
            )}

            {error && !pending && (
              <div className="flex max-w-sm flex-col items-center gap-2 px-6 text-center">
                <p className="font-display text-base font-semibold">Generation stopped</p>
                <p className="text-sm leading-6 text-ink-2">Adjust the prompt or model, then try again.</p>
              </div>
            )}

            {jobStatus === "cancelled" && !pending && !error && !result && (
              <div className="flex max-w-sm flex-col items-center gap-2 px-6 text-center text-ink-2">
                <p className="font-display text-base font-semibold">Generation cancelled</p>
                <p className="text-sm leading-6">Start a new render whenever you&rsquo;re ready.</p>
              </div>
            )}

            {result && !pending && (
              <ViewTransition enter="fade-in" default="none">
                <figure className="flex w-full max-w-md flex-col gap-2 rounded-lg border border-rule p-2">
                  {/* eslint-disable-next-line @next/next/no-img-element -- base64 data URI, next/image gains nothing here */}
                  <img
                    src={`data:image/png;base64,${result.imageBase64}`}
                    alt={result.prompt}
                    className="w-full rounded-md"
                  />
                  <figcaption className="flex items-center justify-between px-1 pb-1 font-mono text-xs text-ink-2">
                    <span>{result.model}</span>
                    <a
                      href={`data:image/png;base64,${result.imageBase64}`}
                      download={result.filename}
                      className="font-medium text-accent-ink underline-offset-4 hover:underline"
                    >
                      Download image
                    </a>
                  </figcaption>
                  <button type="button" onClick={animateResult} className="btn btn--outline btn--sm mx-1 mb-1 self-start">
                    Animate this image
                  </button>
                </figure>
              </ViewTransition>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
