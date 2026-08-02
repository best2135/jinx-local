import Link from "next/link";

import { Logomark } from "@/components/Logomark";

function ChatIcon() {
  return (
    <svg aria-hidden width="20" height="20" viewBox="0 0 24 24" fill="none">
      <path
        d="M4 5.5a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H9l-4.5 4V16.5H6a2 2 0 0 1-2-2z"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function ImageIcon() {
  return (
    <svg aria-hidden width="20" height="20" viewBox="0 0 24 24" fill="none">
      <rect x="3.5" y="4.5" width="17" height="15" rx="3" stroke="currentColor" strokeWidth="1.5" />
      <circle cx="9" cy="10" r="1.6" stroke="currentColor" strokeWidth="1.5" />
      <path
        d="m5 17 4.5-4.5a2 2 0 0 1 2.6-.1L14 14l2-2a2 2 0 0 1 2.7.1L20.5 14"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinejoin="round"
        strokeLinecap="round"
      />
    </svg>
  );
}

function VideoIcon() {
  return (
    <svg aria-hidden width="20" height="20" viewBox="0 0 24 24" fill="none">
      <rect x="3.5" y="5.5" width="13" height="13" rx="3" stroke="currentColor" strokeWidth="1.5" />
      <path
        d="m19.5 9.5 2-1.4a1 1 0 0 1 1.5.9v6a1 1 0 0 1-1.5.9l-2-1.4"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinejoin="round"
        strokeLinecap="round"
      />
    </svg>
  );
}

function ChatPreview() {
  return (
    <div className="card w-full max-w-sm rotate-2 overflow-hidden">
      <div className="flex items-center justify-between border-b border-rule px-4 py-3">
        <span className="mono-label">chat</span>
        <span className="flex items-center gap-1.5 text-xs text-ink-2">
          <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-accent-ink" />
          running locally
        </span>
      </div>
      <div className="flex flex-col gap-3 p-4">
        <div className="flex items-start gap-2">
          <span className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-paper-2 text-ink">
            <Logomark size={12} />
          </span>
          <p className="rounded-2xl rounded-tl-md bg-paper-2 px-3.5 py-2 text-[13px] leading-snug">
            yo what can you actually do
          </p>
        </div>
        <div className="flex justify-end">
          <p className="max-w-[85%] rounded-2xl rounded-tr-md bg-ink px-3.5 py-2 text-[13px] leading-snug text-paper">
            chat, images, video — all on your own hardware, your pick of model for each.
          </p>
        </div>
      </div>
    </div>
  );
}

export default function Home() {
  return (
    <div className="mx-auto flex w-full max-w-6xl flex-1 flex-col px-6">
      <section className="grid flex-1 grid-cols-1 items-center gap-10 py-20 lg:grid-cols-12">
        <div className="flex flex-col gap-6 lg:col-span-7">
          <h1 className="max-w-xl font-display text-4xl font-semibold leading-[1.1] tracking-tight text-balance sm:text-5xl">
            Local AI models, set up and ready to use.
          </h1>
          <p className="max-w-lg text-lg leading-relaxed text-ink-2 text-pretty">
            Chat, image generation, and video generation — one install, running
            entirely on your own machine. No cloud, no accounts, nothing leaves
            your computer.
          </p>

          <div className="flex flex-wrap gap-3">
            <Link href="/chat" className="btn">
              open chat
            </Link>
            <Link href="/image" className="btn btn--outline">
              generate an image
            </Link>
            <Link href="/video" className="btn btn--outline">
              generate a video
            </Link>
          </div>

          <p className="max-w-md text-sm text-ink-2">
            jinx doesn&rsquo;t do the enthusiastic-assistant voice. it just answers.
          </p>
        </div>

        <div className="hidden justify-center lg:col-span-5 lg:flex lg:justify-end">
          <ChatPreview />
        </div>
      </section>

      <section className="grid gap-4 pb-20 sm:grid-cols-3">
        <div className="card flex flex-col gap-3 p-6">
          <span className="grid h-9 w-9 place-items-center rounded-full bg-paper-2 text-ink">
            <ChatIcon />
          </span>
          <h2 className="font-display text-lg font-semibold">A model on your own GPU</h2>
          <p className="text-[15px] leading-relaxed text-ink-2">
            Chat runs on a local model through Ollama, no cloud in the loop. Nothing
            you type ever leaves your machine.
          </p>
        </div>
        <div className="card flex flex-col gap-3 p-6">
          <span className="grid h-9 w-9 place-items-center rounded-full bg-paper-2 text-ink">
            <ImageIcon />
          </span>
          <h2 className="font-display text-lg font-semibold">Multiple image models, your pick</h2>
          <p className="text-[15px] leading-relaxed text-ink-2">
            SDXL out of the box, with Juggernaut XL and Flux.1 Dev available as
            opt-in downloads — all rendered locally, no hosted fallback.
          </p>
        </div>
        <div className="card flex flex-col gap-3 p-6">
          <span className="grid h-9 w-9 place-items-center rounded-full bg-paper-2 text-ink">
            <VideoIcon />
          </span>
          <h2 className="font-display text-lg font-semibold">Video generation, too</h2>
          <p className="text-[15px] leading-relaxed text-ink-2">
            Wan 2.2 renders short clips from a prompt, same local ComfyUI instance
            that handles images.
          </p>
        </div>
      </section>
    </div>
  );
}
