import Link from "next/link";

import { Logomark } from "@/components/Logomark";

const WORKSPACES = [
  { href: "/chat", label: "Chat", detail: "Ollama" },
  { href: "/image", label: "Images", detail: "ComfyUI" },
  { href: "/video", label: "Video", detail: "Persistent jobs" },
] as const;

export default function Home() {
  return (
    <div className="app-page app-home mx-auto flex min-h-full w-full max-w-[1200px] flex-col px-4 sm:px-6">
      <section className="app-home__hero flex min-h-[calc(100dvh-3.5rem)] flex-col items-center justify-center py-16 text-center sm:py-20">
        <div className="app-home__mark mb-7 grid size-12 place-items-center rounded-xl" aria-hidden>
          <Logomark size={22} />
        </div>

        <h1 className="max-w-[820px] font-display text-balance">
          Local AI, without giving up your privacy.
        </h1>

        <p className="mt-6 max-w-[620px] text-[16px] leading-7 text-text-secondary text-pretty sm:text-[17px]">
          Chat, create images, and render video with models running on your own machine.
        </p>

        <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
          <Link href="/chat" className="btn">
            Start a conversation
          </Link>
          <Link href="/image" className="btn btn--outline">
            Open image studio
          </Link>
        </div>

        <div className="app-home__workspaces mt-14 grid w-full max-w-[760px] grid-cols-1 border-y border-border-default sm:grid-cols-3 sm:divide-x sm:divide-border-default">
          {WORKSPACES.map(({ href, label, detail }) => (
            <Link key={href} href={href} className="app-home__workspace group flex min-h-20 items-center justify-between gap-4 px-4 py-4 text-left sm:flex-col sm:items-start sm:justify-center sm:px-6">
              <span className="text-[14px] font-medium text-text-primary">{label}</span>
              <span className="font-mono text-[10px] tracking-[0.02em] text-text-tertiary transition-colors group-hover:text-accent">{detail}</span>
            </Link>
          ))}
        </div>

        <p className="mt-6 max-w-xl text-[12px] leading-5 text-text-tertiary">
          No account. No hosted fallback. Your conversations and generations stay with you.
        </p>
      </section>
    </div>
  );
}
