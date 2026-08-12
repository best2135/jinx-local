"use client";

import { GenerationWorkbench, MediaStageIcon } from "@/components/GenerationWorkbench";
import { useGeneration } from "@/components/GenerationProvider";
import { ModelPicker } from "@/components/ModelPicker";
import { InlineNotice } from "@/components/ui/Primitives";
import type { ModelInfo } from "@/lib/api";

interface VideoClientProps {
  models: ModelInfo[];
  modelLoadError: string | null;
}

export function VideoClient({ models, modelLoadError }: VideoClientProps) {
  const { prompt, setPrompt, model, setModel, submitting, error, jobId, jobStatus, generate } = useGeneration().video;
  const rendering = jobStatus === "queued" || jobStatus === "running";
  const hasSelectedInstalledModel = models.some((item) => item.installed && item.key === model);
  const statusAnnouncement = submitting
    ? "Starting local video generation."
    : jobStatus === "queued"
      ? "Video generation is queued."
      : jobStatus === "running"
        ? "Video generation is in progress."
        : jobStatus === "done"
          ? "Video generation is complete and ready to play or download."
          : "";

  const controls = (
    <form
      name="video-generation"
      className="flex flex-col gap-5 p-5"
      onSubmit={(event) => {
        event.preventDefault();
        void generate();
      }}
    >
      <div>
        <label htmlFor="video-prompt" className="field-label">Prompt</label>
        <p id="video-prompt-help" className="field-description">Describe a clear subject, action, camera, and atmosphere.</p>
        <textarea
          id="video-prompt"
          name="prompt"
          value={prompt}
          onChange={(event) => setPrompt(event.target.value)}
          rows={5}
          placeholder="A cat skateboarding down a hallway, slow tracking shot…"
          autoComplete="off"
          required
          aria-describedby="video-prompt-help"
          className="field-control min-h-36 text-[15px]"
        />
      </div>

      <ModelPicker kind="video" models={models} selectedKey={model} onSelectionChange={setModel} loadError={modelLoadError} />

      {error && <InlineNotice tone="danger">{error}</InlineNotice>}

      <button type="submit" disabled={submitting || rendering || !prompt.trim() || !hasSelectedInstalledModel || Boolean(modelLoadError)} className="btn self-start">
        {submitting ? "Starting…" : rendering ? "Rendering…" : "Generate video"}
      </button>
    </form>
  );

  return (
    <GenerationWorkbench
      controlsTitle="Create a video"
      controlsId="video-controls-title"
      controls={controls}
      stageTitle="Video output"
      stageId="video-preview-title"
      stageStatus={submitting || jobStatus ? <span className="badge">{submitting ? "Starting" : jobStatus === "done" ? "Ready" : jobStatus}</span> : undefined}
      announcement={statusAnnouncement}
      busy={submitting || rendering}
    >
      {!jobId && !submitting && !rendering && !error && (
        <div className="empty-state">
          <MediaStageIcon kind="video" />
          <p>Choose an installed model and start a render. It continues if you leave this page.</p>
        </div>
      )}

      {(submitting || rendering) && (
        <div className="flex w-full max-w-2xl flex-col items-center gap-4 text-center text-text-secondary">
          <div aria-hidden="true" className="flex aspect-video w-full animate-pulse items-center justify-center rounded-lg bg-surface-subtle text-sm">
            {submitting ? "Starting…" : jobStatus === "queued" ? "Queued…" : "Rendering…"}
          </div>
          <p className="max-w-md text-sm leading-6">The render continues locally in the background if you navigate away.</p>
        </div>
      )}

      {error && !submitting && !rendering && (
        <div className="error-state">
          <h2 className="section-title">Video generation failed</h2>
          <p>{error}</p>
        </div>
      )}

      {jobStatus === "done" && jobId && (
        <figure className="flex h-full w-full flex-col">
          <video src={`/api/video/result/${jobId}`} controls className="min-h-0 flex-1 object-contain" aria-label="Generated video" />
          <figcaption className="flex flex-wrap items-center justify-between gap-3 border-t border-border-default px-4 py-3 font-mono text-xs text-text-secondary">
            <span>Local render</span>
            <a href={`/api/video/result/${jobId}`} download={`jinx-video-${jobId}.mp4`} className="font-medium text-accent underline-offset-4 hover:underline">Download video</a>
          </figcaption>
        </figure>
      )}
    </GenerationWorkbench>
  );
}
