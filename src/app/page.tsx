import Link from "next/link";
import { Archive, ArrowRight, Code2, Image as ImageIcon, MessageSquare, Settings, Video } from "lucide-react";

import { Logomark } from "@/components/Logomark";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const RAIL_ICONS = [MessageSquare, ImageIcon, Video, Archive, Code2] as const;

// Fixed light styling, not semantic tokens — this is meant to read as a
// static screenshot of the app (like LM Studio's own product screenshot),
// so it needs to hold contrast against the always-dark hero regardless of
// the site's own light/dark toggle. Tokens would go near-black in dark mode
// and disappear into that backdrop (see AGENTS.md's ParticleField note for
// the sibling bug this section originally shipped with).
function AppPreviewFrame() {
  return (
    <div
      role="img"
      aria-label="Preview of the Jinx chat workspace"
      className="overflow-hidden rounded-2xl border border-neutral-200 bg-white shadow-2xl"
    >
      <div className="flex items-center gap-1.5 border-b border-neutral-200 bg-neutral-50 px-4 py-3">
        <span aria-hidden className="size-2.5 rounded-full bg-red-400" />
        <span aria-hidden className="size-2.5 rounded-full bg-amber-400" />
        <span aria-hidden className="size-2.5 rounded-full bg-emerald-400" />
        <span className="ml-3 font-mono text-[11px] text-neutral-500">jinx — local workspace</span>
      </div>
      <div className="flex h-[20rem] sm:h-[24rem]">
        <div className="hidden w-16 shrink-0 flex-col items-center gap-3 border-r border-neutral-200 bg-neutral-50 py-4 sm:flex">
          {RAIL_ICONS.map((Icon, index) => (
            <span
              key={index}
              className={cn(
                "grid h-9 w-9 place-items-center rounded-lg",
                index === 0 ? "bg-neutral-900 text-white" : "text-neutral-400",
              )}
            >
              <Icon className="size-[17px]" />
            </span>
          ))}
        </div>
        <div className="flex flex-1 flex-col gap-3 p-5 sm:p-6">
          <div className="flex items-start gap-2">
            <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-neutral-100 text-neutral-900">
              <Logomark size={14} />
            </span>
            <p className="rounded-2xl rounded-tl-md bg-neutral-100 px-3.5 py-2 text-sm leading-snug text-neutral-900">
              What can you do?
            </p>
          </div>
          <div className="flex justify-end">
            <p className="max-w-[80%] rounded-2xl rounded-tr-md bg-neutral-900 px-3.5 py-2 text-sm leading-snug text-white">
              Chat, images, and video. All rendered on your own GPU. Nothing leaves this machine.
            </p>
          </div>
          <div className="mt-auto flex items-center rounded-xl border border-neutral-200 bg-white px-3.5 py-2.5 text-sm text-neutral-400">
            Message Jinx…
          </div>
        </div>
      </div>
    </div>
  );
}

const CAPABILITIES = [
  {
    href: "/chat",
    number: "01",
    title: "Keep your conversations local",
    description:
      "Choose a model per conversation, add local context, and optionally create roleplay visuals without sending your prompts to a hosted service.",
    Icon: MessageSquare,
  },
  {
    href: "/image",
    number: "02",
    title: "Create images on your own hardware",
    description:
      "Use local image models through ComfyUI, with model choice and downloads managed from Settings.",
    Icon: ImageIcon,
  },
  {
    href: "/video",
    number: "03",
    title: "Turn prompts into local video",
    description:
      "Queue short clips, join several renders, and keep the work running on your own machine.",
    Icon: Video,
  },
  {
    href: "/code",
    number: "04",
    title: "Work on projects with Jinx beside you",
    description:
      "Edit files with a project explorer, terminal, local context, and reviewable suggestions that never apply changes behind your back.",
    Icon: Code2,
  },
  {
    href: "/archive",
    number: "05",
    title: "Keep every generation within reach",
    description:
      "Review, download, reuse, upscale, animate, and delete local image and video work from one archive.",
    Icon: Archive,
  },
  {
    href: "/settings",
    number: "06",
    title: "Shape the local stack to your workflow",
    description:
      "Manage models, defaults, paired devices, service health, GPU status, and assistant behavior in one place.",
    Icon: Settings,
  },
] as const;

export default function Home() {
  return (
    <div className="flex flex-1 flex-col">
      <section className="relative overflow-hidden bg-neutral-950 text-white">
        <div className="relative mx-auto flex min-h-[calc(100svh-4rem)] w-full max-w-[960px] flex-col items-center justify-center gap-7 px-4 py-24 text-center sm:px-7 sm:py-32">
          <div className="flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.16em] text-white/55">
            <span aria-hidden className="size-1.5 rounded-full bg-emerald-400" />
            local by default
          </div>

          <h1 className="max-w-4xl font-display text-[clamp(3rem,10vw,6.5rem)] leading-[0.96] font-semibold tracking-[-0.06em] text-balance">
            <span className="block">Private AI,</span>
            <span className="block text-white/65">on your machine.</span>
          </h1>

          <p className="max-w-md text-base leading-relaxed text-white/60 text-pretty sm:text-lg">
            Chat, create, code, and keep everything on your machine.
          </p>

          <div className="flex flex-wrap items-center justify-center gap-x-5 gap-y-3">
            <Button asChild size="lg">
              <Link href="/chat">Open Jinx</Link>
            </Button>
            <a
              href="#capabilities-heading"
              className="group inline-flex min-h-11 items-center gap-2 text-sm font-medium text-white/65 underline-offset-4 transition-colors hover:text-white hover:underline"
            >
              Explore capabilities
              <ArrowRight className="size-4 transition-transform group-hover:translate-x-0.5" />
            </a>
          </div>
        </div>
      </section>

      <div className="mx-auto w-full max-w-[1100px] px-4 py-16 sm:px-7 sm:py-24">
        <AppPreviewFrame />
      </div>

      <div className="mx-auto w-full max-w-[1400px] flex-1 px-4 sm:px-7">
        <section aria-labelledby="capabilities-heading" className="py-8 pb-20 sm:py-12 sm:pb-28">
          <div className="mb-10 max-w-xl">
            <p className="mb-3 font-mono text-xs uppercase tracking-wide text-muted-foreground">What you can do</p>
            <h2 id="capabilities-heading" className="font-display text-2xl font-semibold tracking-tight text-balance sm:text-3xl">
              One workspace for conversation and creation.
            </h2>
          </div>

          <ol className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {CAPABILITIES.map(({ href, number, title, description, Icon }) => (
              <li key={href}>
                <Link
                  href={href}
                  className="group flex min-h-52 flex-col gap-4 rounded-2xl bg-muted/45 p-5 transition-colors hover:bg-muted sm:p-6"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-xs text-muted-foreground">{number}</span>
                    <span className="grid size-9 place-items-center rounded-full bg-background text-foreground transition-transform group-hover:scale-105">
                      <Icon className="size-[17px]" />
                    </span>
                  </div>
                  <h3 className="font-display text-lg font-semibold leading-snug tracking-tight">{title}</h3>
                  <p className="text-sm leading-relaxed text-muted-foreground">{description}</p>
                  <span className="mt-auto flex items-center gap-2 text-sm font-medium text-muted-foreground transition-colors group-hover:text-foreground">
                    Explore
                    <ArrowRight className="size-4 transition-transform group-hover:translate-x-0.5" />
                  </span>
                </Link>
              </li>
            ))}
          </ol>
        </section>
      </div>
    </div>
  );
}
