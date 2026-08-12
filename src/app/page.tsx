import Link from "next/link";

import { Logomark } from "@/components/Logomark";
import { StatusDot } from "@/components/ui/Primitives";

function ChatIcon() {
  return (
    <svg aria-hidden width="20" height="20" viewBox="0 0 24 24" fill="none">
      <path d="M4 5.5a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H9l-4.5 4V16.5H6a2 2 0 0 1-2-2z" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
    </svg>
  );
}

function ImageIcon() {
  return (
    <svg aria-hidden width="20" height="20" viewBox="0 0 24 24" fill="none">
      <rect x="3.5" y="4.5" width="17" height="15" rx="3" stroke="currentColor" strokeWidth="1.5" />
      <circle cx="9" cy="10" r="1.6" stroke="currentColor" strokeWidth="1.5" />
      <path d="m5 17 4.5-4.5a2 2 0 0 1 2.6-.1L14 14l2-2a2 2 0 0 1 2.7.1L20.5 14" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

function VideoIcon() {
  return (
    <svg aria-hidden width="20" height="20" viewBox="0 0 24 24" fill="none">
      <rect x="3.5" y="5.5" width="13" height="13" rx="3" stroke="currentColor" strokeWidth="1.5" />
      <path d="m19.5 9.5 2-1.4a1 1 0 0 1 1.5.9v6a1 1 0 0 1-1.5.9l-2-1.4" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

function ArrowIcon() {
  return (
    <svg aria-hidden width="18" height="18" viewBox="0 0 24 24" fill="none">
      <path d="M5 12h14M14 7l5 5-5 5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function WorkspacePreview() {
  return (
    <aside role="group" aria-label="Jinx local workspace preview" className="app-home-preview w-full max-w-md overflow-hidden border border-border-default bg-surface">
      <div className="flex min-h-11 items-center justify-between border-b border-border-default px-4">
        <span className="text-xs font-medium text-text-secondary">Local workspace</span>
        <span className="flex items-center gap-2 text-xs text-text-tertiary">
          <StatusDot tone="info" />
          Private by design
        </span>
      </div>
      <div className="flex min-h-72 flex-col justify-end gap-5 p-5 sm:p-6">
        <div className="flex max-w-[88%] items-start gap-3">
          <span className="grid size-8 shrink-0 place-items-center rounded-full border border-border-default bg-surface-subtle text-text-primary">
            <Logomark size={14} />
          </span>
          <div className="pt-1">
            <p className="mb-1 text-xs font-medium text-text-tertiary">Jinx</p>
            <p className="text-[15px] leading-6 text-text-primary">Your model is ready. What should we make?</p>
          </div>
        </div>
        <div className="flex justify-end">
          <p className="max-w-[82%] rounded-[var(--radius-panel)] rounded-br-[var(--radius-detail)] bg-text-primary px-3.5 py-2.5 text-[13px] leading-5 text-surface">
            Explore a scene and keep every prompt on this machine.
          </p>
        </div>
        <div className="flex min-h-12 items-center justify-between gap-3 rounded-[var(--radius-field)] border border-border-default bg-surface-subtle px-3">
          <span className="truncate text-sm text-text-tertiary">Send a message</span>
          <span className="font-mono text-[11px] text-text-tertiary">local-model</span>
        </div>
      </div>
      <div className="grid grid-cols-3 divide-x divide-border-default border-t border-border-default">
        {[["Chat", "Ollama"], ["Create", "ComfyUI"], ["Archive", "SQLite"]].map(([label, detail]) => (
          <div key={label} className="px-3 py-3">
            <p className="text-xs font-medium text-text-primary">{label}</p>
            <p className="mt-0.5 font-mono text-[10px] text-text-tertiary">{detail}</p>
          </div>
        ))}
      </div>
    </aside>
  );
}

const CAPABILITIES = [
  { href: "/chat", number: "01", title: "A model on your own GPU", description: "Chat runs through local Ollama models with conversation tools, personas, memory, and lore close at hand.", Icon: ChatIcon },
  { href: "/image", number: "02", title: "An image studio without a cloud", description: "Choose an installed ComfyUI model, write a prompt, and keep the result in your private generation archive.", Icon: ImageIcon },
  { href: "/video", number: "03", title: "Long-running video jobs that persist", description: "Queue Wan video work locally and move around Jinx while the shared generation workspace tracks progress.", Icon: VideoIcon },
] as const;

export default function Home() {
  return (
    <div className="app-page app-home mx-auto flex w-full max-w-[1400px] shrink-0 flex-col px-4 sm:px-6">
      <section className="app-home__hero grid min-h-[calc(100dvh-2.75rem)] grid-cols-1 items-center gap-12 border-b border-border-default py-14 lg:grid-cols-12 lg:gap-20 lg:py-20">
        <div className="app-home__copy flex flex-col gap-6 lg:col-span-7">
          <span className="flex items-center gap-2 font-mono text-[11px] text-text-tertiary">
            <StatusDot tone="info" />
            Local AI workspace
          </span>
          <h1 className="max-w-2xl font-display font-semibold text-balance">Your models.<br />Your machine.</h1>
          <p className="max-w-xl text-[17px] leading-7 text-text-secondary text-pretty">
            Talk, render, and explore from one precise workspace. Jinx connects your local models without sending prompts to a hosted fallback.
          </p>
          <div className="flex flex-wrap gap-3">
            <Link href="/chat" className="btn">Open chat</Link>
            <Link href="/image" className="btn btn--outline">Open studio</Link>
          </div>
          <div className="flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-border-default pt-4 font-mono text-[11px] text-text-tertiary">
            <span>Ollama · ComfyUI · SQLite</span>
            <span>No account</span>
            <span>Local archive</span>
          </div>
        </div>
        <div className="app-home__preview flex justify-center lg:col-span-5 lg:justify-end">
          <WorkspacePreview />
        </div>
      </section>

      <section aria-labelledby="capabilities-heading" className="app-home__capabilities grid gap-10 py-14 sm:py-16 lg:grid-cols-12 lg:gap-16">
        <div className="lg:col-span-4">
          <p className="mb-3 font-mono text-[11px] text-text-tertiary">Three local workflows</p>
          <h2 id="capabilities-heading" className="max-w-xs font-display text-2xl font-semibold tracking-tight text-balance sm:text-3xl">
            One workspace for conversation and creation.
          </h2>
        </div>
        <ol className="border-b border-border-default lg:col-span-8">
          {CAPABILITIES.map(({ href, number, title, description, Icon }) => (
            <li key={href} className="border-t border-border-default first:border-t-0 lg:first:border-t">
              <Link href={href} className="app-home__capability group -mx-3 grid min-h-28 gap-4 rounded-[var(--radius-field)] px-3 py-6 sm:grid-cols-[2.5rem_2.75rem_minmax(10rem,0.8fr)_minmax(0,1.2fr)_1.5rem] sm:items-start">
                <span className="pt-1 font-mono text-[11px] text-text-tertiary">{number}</span>
                <span className="grid h-10 w-10 place-items-center rounded-[var(--radius-control)] border border-border-default bg-surface-subtle text-text-primary transition-colors group-hover:bg-surface-hover"><Icon /></span>
                <h3 className="font-display text-lg font-semibold leading-snug tracking-tight">{title}</h3>
                <p className="text-[15px] leading-6 text-text-secondary">{description}</p>
                <span className="hidden pt-1 text-text-tertiary transition-colors group-hover:text-text-primary sm:block"><ArrowIcon /></span>
              </Link>
            </li>
          ))}
        </ol>
      </section>
    </div>
  );
}
