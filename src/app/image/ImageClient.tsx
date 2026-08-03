"use client";

import { useEffect, ViewTransition } from "react";
import { useRouter } from "next/navigation";

import { useGeneration } from "@/components/GenerationProvider";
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

export function ImageClient({ models }: { models: ModelInfo[] }) {
  const { prompt, setPrompt, model, setModel, pending, error, result, generate } = useGeneration().image;
  const router = useRouter();

  useEffect(() => {
    const fallback = models.find((m) => m.installed) ?? models[0];
    if (!model && fallback?.key) setModel(fallback.key);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [models]);

  function pick(m: ModelInfo) {
    if (m.installed) {
      setModel(m.key);
    } else {
      router.push(`/settings?download=image:${m.key}`);
    }
  }

  return (
    <div className="mx-auto grid w-full max-w-6xl grid-cols-1 gap-6 px-6 py-8 lg:grid-cols-12">
      <div className="card overflow-hidden lg:col-span-5">
        <div className="flex items-center justify-between border-b border-rule px-5 py-3.5">
          <h1 className="font-display text-base font-semibold">image gen</h1>
        </div>

        <form
          className="flex flex-col gap-5 p-5"
          onSubmit={(e) => {
            e.preventDefault();
            void generate();
          }}
        >
          <div>
            <label htmlFor="image-prompt" className="mb-2 block font-display text-sm font-semibold">
              prompt
            </label>
            <textarea
              id="image-prompt"
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              rows={4}
              placeholder="a cat riding a skateboard…"
              autoComplete="off"
              className="w-full resize-none rounded-lg border border-rule bg-paper px-3.5 py-2.5 text-[15px] outline-none focus-visible:border-accent-ink"
            />
          </div>

          {models.length > 0 && (
            <fieldset>
              <legend className="mb-2 font-display text-sm font-semibold">model</legend>
              <div className="flex flex-col gap-2">
                {models.map((m) => (
                  <label
                    key={m.key}
                    className={
                      "flex cursor-pointer items-start gap-3 rounded-lg border px-3.5 py-3 text-sm transition-colors has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-accent-ink has-[:focus-visible]:ring-offset-2 has-[:focus-visible]:ring-offset-paper " +
                      (model === m.key ? "border-ink" : "border-rule hover:bg-paper-2") +
                      (m.installed ? "" : " opacity-70")
                    }
                  >
                    <input
                      type="radio"
                      name="model"
                      value={m.key}
                      checked={model === m.key}
                      onChange={() => pick(m)}
                      className="sr-only"
                    />
                    <span
                      aria-hidden
                      className={"mt-1 h-2 w-2 shrink-0 rounded-full " + (model === m.key ? "bg-ink" : "bg-rule")}
                    />
                    <span className="flex flex-1 flex-col">
                      <span className="font-medium">{m.label}</span>
                      {m.hint && <span className="text-[13px] text-ink-2">{m.hint}</span>}
                    </span>
                    {!m.installed && (
                      <span className="mono-label shrink-0 rounded-full bg-paper-2 px-2 py-0.5">not installed</span>
                    )}
                  </label>
                ))}
              </div>
            </fieldset>
          )}

          <button type="submit" disabled={pending || !prompt.trim() || models.length === 0} className="btn self-start">
            {pending ? "generating…" : "generate"}
          </button>
        </form>

        {error && (
          <p role="alert" className="border-t border-rule px-5 py-2.5 text-sm text-accent-ink">
            {error}
          </p>
        )}
      </div>

      <div className="flex flex-col lg:col-span-7">
        <div className="card flex min-h-[24rem] flex-1 flex-col overflow-hidden lg:min-h-0">
          <div className="flex items-center justify-between border-b border-rule px-5 py-3.5">
            <h2 className="font-display text-base font-semibold">preview</h2>
            {result && (
              <span className="mono-label rounded-full bg-paper-2 px-2.5 py-1">
                {result.backend === "local" ? "local" : "cloud fallback"}
              </span>
            )}
          </div>

          <div className="flex flex-1 items-center justify-center p-5">
            {!result && !pending && (
              <div className="flex flex-col items-center gap-3 px-6 text-center text-ink-2">
                <span className="grid h-11 w-11 place-items-center rounded-full bg-paper-2">
                  <PreviewIcon />
                </span>
                <p className="text-sm">your generated image shows up here. pick a model and describe something.</p>
              </div>
            )}

            {pending && (
              <div
                aria-hidden
                className="flex aspect-square w-full max-w-md animate-pulse items-center justify-center rounded-lg bg-paper-2 text-sm text-ink-2"
              >
                rendering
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
                      className="font-medium text-accent-ink hover:underline"
                    >
                      download
                    </a>
                  </figcaption>
                </figure>
              </ViewTransition>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
