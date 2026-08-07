"use client";

import { useGeneration } from "@/components/GenerationProvider";
import { ModelPicker } from "@/components/ModelPicker";
import type { ModelInfo } from "@/lib/api";

function PreviewIcon() {
  return (
    <svg aria-hidden width="26" height="26" viewBox="0 0 24 24" fill="none">
      <rect x="3.5" y="4.5" width="17" height="15" rx="3" stroke="currentColor" strokeWidth="1.4" />
      <path d="m9.5 9 6 3-6 3z" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" />
    </svg>
  );
}

interface VideoClientProps {
  models: ModelInfo[];
  modelLoadError: string | null;
}

export function VideoClient({ models, modelLoadError }: VideoClientProps) {
  const { prompt, setPrompt, model, setModel, submitting, error, jobId, jobStatus, generate } =
    useGeneration().video;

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

  return (
    <div className="studio-workbench studio-workbench--video grid w-full grid-cols-1 gap-6 lg:grid-cols-12">
      <section className="studio-panel studio-panel--controls card overflow-hidden lg:col-span-5" aria-labelledby="video-controls-title">
        <div className="studio-control-header flex items-center justify-between border-b border-rule px-5 py-4">
          <div>
            <p className="eyebrow">video / queue</p>
            <h2 id="video-controls-title" className="mt-1 font-display text-[18px] font-semibold tracking-[-0.03em]">
              Direct a clip
            </h2>
          </div>
          <span className="studio-runtime-tag mono-label"><span aria-hidden className="studio-runtime-dot" /> local</span>
        </div>

        <form
          name="video-generation"
          className="flex flex-col gap-5 p-5"
          onSubmit={(event) => {
            event.preventDefault();
            void generate();
          }}
        >
          <div>
            <label htmlFor="video-prompt" className="mb-2 block font-display text-sm font-semibold">
              Describe the shot
            </label>
            <textarea
              id="video-prompt"
              name="prompt"
              value={prompt}
              onChange={(event) => setPrompt(event.target.value)}
              rows={4}
              placeholder="a cat skateboarding down a hallway…"
              autoComplete="off"
              required
              className="field-control min-h-32 text-[15px]"
            />
          </div>

          <ModelPicker
            kind="video"
            models={models}
            selectedKey={model}
            onSelectionChange={setModel}
            loadError={modelLoadError}
          />

          <button
            type="submit"
            disabled={
              submitting ||
              rendering ||
              !prompt.trim() ||
              !hasSelectedInstalledModel ||
              Boolean(modelLoadError)
            }
            className="btn btn--accent self-start"
          >
            {submitting ? "starting…" : rendering ? "rendering…" : "generate video"}
          </button>
        </form>

        {error && (
          <p role="alert" className="border-t border-rule px-5 py-2.5 text-sm text-accent-ink">
            {error}
          </p>
        )}
      </section>

      <section className="studio-panel studio-panel--preview flex flex-col lg:col-span-7" aria-labelledby="video-preview-title">
          <div className="card flex min-h-[24rem] flex-1 flex-col overflow-hidden lg:min-h-[32rem]">
          <div className="studio-stage-header flex items-center justify-between border-b border-rule px-5 py-4">
            <div>
              <p className="eyebrow">render stage</p>
              <h2 id="video-preview-title" className="mt-1 font-display text-[18px] font-semibold tracking-[-0.03em]">
                Video output
              </h2>
            </div>
            {(submitting || jobStatus) && (
              <span className="mono-label rounded-full bg-paper-2 px-2.5 py-1">
                {submitting ? "starting" : jobStatus === "done" ? "ready" : jobStatus}
              </span>
            )}
          </div>

          <p className="sr-only" role="status" aria-live="polite" aria-atomic="true">
            {statusAnnouncement}
          </p>

          <div className="flex flex-1 items-center justify-center p-5" aria-busy={submitting || rendering}>
            {!jobId && !submitting && !rendering && !error && (
              <div className="flex flex-col items-center gap-3 px-6 text-center text-ink-2">
                <span className="grid h-11 w-11 place-items-center rounded-full bg-paper-2">
                  <PreviewIcon />
                </span>
                <p className="max-w-sm text-sm leading-6">
                  Choose a downloaded model and start a render. It continues in the background if you leave this page.
                </p>
              </div>
            )}

            {(submitting || rendering) && (
              <div className="flex flex-col items-center gap-3 px-6 text-center text-ink-2">
                <div
                  aria-hidden="true"
                  className="flex aspect-video w-full max-w-md animate-pulse items-center justify-center rounded-lg bg-paper-2 text-sm"
                >
                  {submitting ? "starting…" : jobStatus === "queued" ? "queued…" : "rendering…"}
                </div>
                <p className="max-w-md text-sm leading-6">
                  Video generation runs locally in the background. You can leave this page and check back later.
                </p>
              </div>
            )}

            {error && !submitting && !rendering && (
              <div className="flex max-w-sm flex-col items-center gap-2 px-6 text-center">
                <p className="font-display text-base font-semibold text-accent-ink">video generation failed</p>
                <p className="text-sm leading-6 text-ink-2">{error}</p>
              </div>
            )}

            {jobStatus === "done" && jobId && (
              <figure className="flex w-full max-w-md flex-col gap-2 rounded-lg border border-rule p-2">
                <video
                  src={`/api/video/result/${jobId}`}
                  controls
                  className="w-full rounded-md"
                  aria-label="Generated video"
                />
                <figcaption className="flex items-center justify-between px-1 pb-1 font-mono text-xs text-ink-2">
                  <span>local render</span>
                  <a
                    href={`/api/video/result/${jobId}`}
                    download={`jinx-video-${jobId}.mp4`}
                    className="font-medium text-accent-ink underline-offset-4 hover:underline"
                  >
                    download video
                  </a>
                </figcaption>
              </figure>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
