"use client";

import { ViewTransition } from "react";

import { useGeneration } from "@/components/GenerationProvider";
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
  const { prompt, setPrompt, model, setModel, pending, error, result, generate } = useGeneration().image;
  const hasSelectedInstalledModel = models.some((item) => item.installed && item.key === model);
  const statusAnnouncement = pending
    ? "Image generation is in progress."
    : result
      ? "Image generation is complete and ready to download."
      : "";

  return (
    <div className="studio-workbench studio-workbench--image grid w-full grid-cols-1 gap-6 lg:grid-cols-12">
      <section className="studio-panel studio-panel--controls card overflow-hidden lg:col-span-5" aria-labelledby="image-controls-title">
        <div className="studio-control-header flex items-center justify-between border-b border-rule px-5 py-4">
          <div>
            <p className="eyebrow">image / create</p>
            <h2 id="image-controls-title" className="mt-1 font-display text-[18px] font-semibold tracking-[-0.03em]">
              Build a frame
            </h2>
          </div>
          <span className="studio-runtime-tag mono-label"><span aria-hidden className="studio-runtime-dot" /> local</span>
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
              Describe the scene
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

          <button
            type="submit"
            disabled={pending || !prompt.trim() || !hasSelectedInstalledModel || Boolean(modelLoadError)}
            className="btn btn--accent self-start"
          >
            {pending ? "generating…" : "generate image"}
          </button>
        </form>

        {error && (
          <p role="alert" className="border-t border-rule px-5 py-2.5 text-sm text-accent-ink">
            {error}
          </p>
        )}
      </section>

      <section className="studio-panel studio-panel--preview flex flex-col lg:col-span-7" aria-labelledby="image-preview-title">
        <div className="card flex min-h-[24rem] flex-1 flex-col overflow-hidden lg:min-h-[32rem]">
          <div className="studio-stage-header flex items-center justify-between border-b border-rule px-5 py-4">
            <div>
              <p className="eyebrow">render stage</p>
              <h2 id="image-preview-title" className="mt-1 font-display text-[18px] font-semibold tracking-[-0.03em]">
                Image output
              </h2>
            </div>
            {result && <span className="mono-label rounded-full bg-paper-2 px-2.5 py-1">local render</span>}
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
                  Your generated image appears here. Choose a downloaded model and describe what to render.
                </p>
              </div>
            )}

            {pending && (
              <div
                aria-hidden="true"
                className="flex aspect-square w-full max-w-md animate-pulse items-center justify-center rounded-lg bg-paper-2 text-sm text-ink-2"
              >
                rendering locally…
              </div>
            )}

            {error && !pending && (
              <div className="flex max-w-sm flex-col items-center gap-2 px-6 text-center">
                <p className="font-display text-base font-semibold">generation stopped</p>
                <p className="text-sm leading-6 text-ink-2">Adjust the prompt or model, then try again.</p>
              </div>
            )}

            {result && !pending && (
              <ViewTransition enter="fade-in" default="none">
                <figure className="flex w-full max-w-md flex-col gap-2 rounded-lg border border-rule p-2">
                  {/* eslint-disable-next-line @next/next/no-img-element -- base64 data URI, next/image gains nothing here */}
                  <img
                    src={`data:image/png;base64,${result.imageBase64}`}
                    alt={result.prompt}
                    width={1024}
                    height={1024}
                    className="w-full rounded-md"
                  />
                  <figcaption className="flex items-center justify-between px-1 pb-1 font-mono text-xs text-ink-2">
                    <span>{result.model}</span>
                    <a
                      href={`data:image/png;base64,${result.imageBase64}`}
                      download={result.filename}
                      className="font-medium text-accent-ink underline-offset-4 hover:underline"
                    >
                      download image
                    </a>
                  </figcaption>
                </figure>
              </ViewTransition>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
