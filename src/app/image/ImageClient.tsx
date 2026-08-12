"use client";

import { ViewTransition } from "react";

import { GenerationWorkbench, MediaStageIcon } from "@/components/GenerationWorkbench";
import { useGeneration } from "@/components/GenerationProvider";
import { ModelPicker } from "@/components/ModelPicker";
import { InlineNotice } from "@/components/ui/Primitives";
import type { ModelInfo } from "@/lib/api";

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

  const controls = (
    <form
      name="image-generation"
      className="flex flex-col gap-5 p-5"
      onSubmit={(event) => {
        event.preventDefault();
        void generate();
      }}
    >
      <div>
        <label htmlFor="image-prompt" className="field-label">Prompt</label>
        <p id="image-prompt-help" className="field-description">Describe the subject, setting, light, and composition.</p>
        <textarea
          id="image-prompt"
          name="prompt"
          value={prompt}
          onChange={(event) => setPrompt(event.target.value)}
          rows={5}
          placeholder="A cat riding a skateboard through a quiet station…"
          autoComplete="off"
          required
          aria-describedby="image-prompt-help"
          className="field-control min-h-36 text-[15px]"
        />
      </div>

      <ModelPicker kind="image" models={models} selectedKey={model} onSelectionChange={setModel} loadError={modelLoadError} />

      {error && <InlineNotice tone="danger">{error}</InlineNotice>}

      <button type="submit" disabled={pending || !prompt.trim() || !hasSelectedInstalledModel || Boolean(modelLoadError)} className="btn self-start">
        {pending ? "Generating…" : "Generate image"}
      </button>
    </form>
  );

  return (
    <GenerationWorkbench
      controlsTitle="Create an image"
      controlsId="image-controls-title"
      controls={controls}
      stageTitle="Image output"
      stageId="image-preview-title"
      stageStatus={result ? <span className="badge">Ready</span> : undefined}
      announcement={statusAnnouncement}
      busy={pending}
    >
      {!result && !pending && !error && (
        <div className="empty-state">
          <MediaStageIcon kind="image" />
          <p>Choose an installed model and write a prompt. The render will appear here.</p>
        </div>
      )}

      {pending && (
        <div aria-hidden="true" className="flex aspect-square w-full max-w-xl animate-pulse items-center justify-center rounded-lg bg-surface-subtle text-sm text-text-secondary">
          Rendering locally…
        </div>
      )}

      {error && !pending && (
        <div className="error-state">
          <h2 className="section-title">Generation stopped</h2>
          <p>Adjust the prompt or model, then try again.</p>
        </div>
      )}

      {result && !pending && (
        <ViewTransition enter="fade-in" default="none">
          <figure className="flex h-full w-full flex-col">
            {/* eslint-disable-next-line @next/next/no-img-element -- base64 data URI, next/image gains nothing here */}
            <img src={`data:image/png;base64,${result.imageBase64}`} alt={result.prompt} width={1024} height={1024} className="min-h-0 flex-1 object-contain" />
            <figcaption className="flex flex-wrap items-center justify-between gap-3 border-t border-border-default px-4 py-3 font-mono text-xs text-text-secondary">
              <span className="truncate">{result.model}</span>
              <a href={`data:image/png;base64,${result.imageBase64}`} download={result.filename} className="font-medium text-accent underline-offset-4 hover:underline">Download image</a>
            </figcaption>
          </figure>
        </ViewTransition>
      )}
    </GenerationWorkbench>
  );
}
