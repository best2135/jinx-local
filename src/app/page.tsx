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

function ArrowIcon() {
  return (
    <svg aria-hidden width="18" height="18" viewBox="0 0 24 24" fill="none">
      <path
        d="M5 12h14M14 7l5 5-5 5"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function ChatPreview() {
  return (
    <div
      role="group"
      aria-label="Example local chat"
      className="card studio-home-preview w-full max-w-sm overflow-hidden"
    >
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
            chat, images, video. all on your own hardware, your pick of model for each.
          </p>
        </div>
      </div>
    </div>
  );
}

const CAPABILITIES = [
  {
    href: "/chat",
    number: "01",
    title: "A model on your own GPU",
    description:
      "Chat runs on a local model through Ollama, no cloud in the loop. Nothing you type ever leaves your machine.",
    Icon: ChatIcon,
  },
  {
    href: "/image",
    number: "02",
    title: "Multiple image models, your pick",
    description:
      "SDXL out of the box, with Juggernaut XL and Flux.1 Dev available as opt-in downloads. All rendered locally, no hosted fallback.",
    Icon: ImageIcon,
  },
  {
    href: "/video",
    number: "03",
    title: "Video generation, too",
    description:
      "Wan 2.2 renders short clips from a prompt, same local ComfyUI instance that handles images.",
    Icon: VideoIcon,
  },
] as const;

export default function Home() {
  return (
    <div className="studio-page studio-home mx-auto flex w-full max-w-[1400px] flex-1 flex-col px-4 sm:px-7">
      <section className="studio-home__hero grid flex-1 grid-cols-1 items-center gap-12 border-b border-rule pt-12 pb-16 sm:pt-16 sm:pb-24 lg:grid-cols-12 lg:gap-16 lg:pt-20 lg:pb-28">
        <div className="studio-home__copy flex flex-col gap-6 lg:col-span-7">
          <div className="flex flex-wrap items-center gap-3">
            <span className="eyebrow">local creative workstation</span>
            <span className="inline-flex items-center gap-2 border-l border-rule pl-3 text-xs text-ink-2">
              <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-mint" />
              ready on this machine
            </span>
          </div>
          <h1 className="max-w-2xl font-display text-4xl leading-none font-semibold tracking-tight text-balance sm:text-5xl lg:text-6xl">
            A private studio for local models.
          </h1>
          <p className="max-w-lg text-lg leading-relaxed text-ink-2 text-pretty">
            Talk to your models, render images, and queue video jobs from one
            calm workspace. Everything runs on your hardware, with the model
            you choose.
          </p>

          <div className="flex flex-wrap gap-3">
            <Link href="/chat" className="btn btn--accent">
              open chat
            </Link>
            <Link href="/image" className="btn btn--outline">
              generate an image
            </Link>
            <Link href="/video" className="btn btn--outline">
              generate a video
            </Link>
          </div>

          <div className="flex flex-wrap items-center gap-4 border-t border-rule pt-4 text-xs text-ink-2">
            <span className="mono-label">ollama / comfyui / sqlite</span>
            <span>no account</span>
            <span>no cloud fallback</span>
          </div>
        </div>

        <div className="studio-home__preview hidden justify-center lg:col-span-5 lg:flex lg:justify-end">
          <ChatPreview />
        </div>
      </section>

      <section
        aria-labelledby="capabilities-heading"
        className="studio-home__capabilities grid gap-8 py-14 sm:py-16 lg:grid-cols-12 lg:gap-12"
      >
        <div className="lg:col-span-4">
          <p className="mono-label mb-3">capability index</p>
          <h2
            id="capabilities-heading"
            className="max-w-xs font-display text-2xl font-semibold tracking-tight text-balance sm:text-3xl"
          >
            Three surfaces. One local runtime.
          </h2>
        </div>

        <ol className="border-b border-rule lg:col-span-8">
          {CAPABILITIES.map(({ href, number, title, description, Icon }) => (
            <li key={href} className="border-t border-rule first:border-t-0 lg:first:border-t">
              <Link
                href={href}
                className="studio-home__capability group -mx-3 grid min-h-28 gap-4 rounded-xl px-3 py-6 transition-colors hover:bg-paper-2 sm:grid-cols-[2.5rem_2.75rem_minmax(10rem,0.8fr)_minmax(0,1.2fr)_1.5rem] sm:items-start"
              >
                <span className="mono-label pt-1">{number}</span>
                <span className="grid h-10 w-10 place-items-center rounded-full bg-paper-2 text-ink transition-colors group-hover:bg-paper">
                  <Icon />
                </span>
                <h3 className="font-display text-lg font-semibold leading-snug tracking-tight">
                  {title}
                </h3>
                <p className="text-[15px] leading-relaxed text-ink-2">{description}</p>
                <span className="hidden pt-1 text-ink-2 transition-transform group-hover:translate-x-0.5 group-hover:text-ink sm:block">
                  <ArrowIcon />
                </span>
              </Link>
            </li>
          ))}
        </ol>
      </section>
    </div>
  );
}
