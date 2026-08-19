import Link from "next/link";
import { Archive, ArrowRight, Image as ImageIcon, MessageSquare, Video } from "lucide-react";

import { Logomark } from "@/components/Logomark";
import { ParticleField } from "@/components/ParticleField";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const RAIL_ICONS = [MessageSquare, ImageIcon, Video, Archive] as const;

function AppPreviewFrame() {
  return (
    <div
      role="img"
      aria-label="Preview of the Jinx chat workspace"
      className="overflow-hidden rounded-2xl border border-border bg-card shadow-2xl"
    >
      <div className="flex items-center gap-1.5 border-b border-border bg-muted/60 px-4 py-3">
        <span aria-hidden className="size-2.5 rounded-full bg-red-400/70" />
        <span aria-hidden className="size-2.5 rounded-full bg-amber-400/70" />
        <span aria-hidden className="size-2.5 rounded-full bg-emerald-400/70" />
        <span className="ml-3 font-mono text-[11px] text-muted-foreground">jinx — local workspace</span>
      </div>
      <div className="flex h-[22rem] sm:h-[26rem]">
        <div className="hidden w-16 shrink-0 flex-col items-center gap-3 border-r border-sidebar-border bg-sidebar py-4 sm:flex">
          {RAIL_ICONS.map((Icon, index) => (
            <span
              key={index}
              className={cn(
                "grid h-9 w-9 place-items-center rounded-lg",
                index === 0 ? "bg-sidebar-accent text-sidebar-accent-foreground" : "text-sidebar-foreground/60",
              )}
            >
              <Icon className="size-[17px]" />
            </span>
          ))}
        </div>
        <div className="flex flex-1 flex-col gap-3 p-5 sm:p-6">
          <div className="flex items-start gap-2">
            <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-muted text-foreground">
              <Logomark size={14} />
            </span>
            <p className="rounded-2xl rounded-tl-md bg-muted px-3.5 py-2 text-sm leading-snug">What can you do?</p>
          </div>
          <div className="flex justify-end">
            <p className="max-w-[80%] rounded-2xl rounded-tr-md bg-primary px-3.5 py-2 text-sm leading-snug text-primary-foreground">
              Chat, images, and video — all rendered on your own GPU. Nothing leaves this machine.
            </p>
          </div>
          <div className="mt-auto flex items-center rounded-xl border border-border bg-background px-3.5 py-2.5 text-sm text-muted-foreground">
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
    title: "A model on your own GPU",
    description:
      "Chat runs on a local model through Ollama, no cloud in the loop. Nothing you type ever leaves your machine.",
    Icon: MessageSquare,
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
    Icon: Video,
  },
] as const;

export default function Home() {
  return (
    <div className="flex flex-1 flex-col">
      <section className="relative overflow-hidden bg-neutral-950 text-white">
        <ParticleField className="pointer-events-none absolute inset-0 h-full w-full" />
        <div className="relative mx-auto flex w-full max-w-[900px] flex-col items-center gap-6 px-4 py-24 text-center sm:px-7 sm:py-32">
          <div className="flex flex-wrap items-center justify-center gap-3">
            <Badge variant="secondary" className="border-white/10 bg-white/10 text-white hover:bg-white/10">
              Private by default
            </Badge>
            <span className="inline-flex items-center gap-2 text-xs text-white/60">
              <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
              ready on this machine
            </span>
          </div>

          <h1 className="max-w-3xl font-display text-[clamp(2.6rem,9vw,4.75rem)] leading-[1.04] font-semibold tracking-tight text-balance">
            Private AI, on your machine.
          </h1>

          <p className="max-w-xl text-lg leading-relaxed text-white/70 text-pretty">
            Chat with local models, create images, and queue video jobs from one
            focused workspace. You choose the model; your machine does the work.
          </p>

          <div className="flex flex-wrap items-center justify-center gap-3">
            <Button asChild size="lg">
              <Link href="/chat">Open Jinx</Link>
            </Button>
            <Button
              asChild
              variant="outline"
              size="lg"
              className="border-white/20 bg-transparent text-white hover:bg-white/10 hover:text-white"
            >
              <a href="#capabilities-heading">See what it can do</a>
            </Button>
          </div>

          <div className="flex flex-wrap items-center justify-center gap-4 pt-2 text-xs text-white/50">
            <span className="font-mono uppercase tracking-wide">Ollama / ComfyUI / SQLite</span>
            <span>No account</span>
            <span>No cloud fallback</span>
          </div>
        </div>
      </section>

      <div className="mx-auto -mt-14 w-full max-w-[1100px] px-4 sm:-mt-20 sm:px-7">
        <AppPreviewFrame />
      </div>

      <div className="mx-auto w-full max-w-[1400px] flex-1 px-4 sm:px-7">
        <section aria-labelledby="capabilities-heading" className="grid gap-8 py-16 sm:py-20 lg:grid-cols-12 lg:gap-12">
          <div className="lg:col-span-4">
            <p className="mb-3 font-mono text-xs uppercase tracking-wide text-muted-foreground">
              What you can do
            </p>
            <h2
              id="capabilities-heading"
              className="max-w-xs font-display text-2xl font-semibold tracking-tight text-balance sm:text-3xl"
            >
              One workspace for conversation and creation.
            </h2>
          </div>

          <ol className="border-b border-border lg:col-span-8">
            {CAPABILITIES.map(({ href, number, title, description, Icon }) => (
              <li key={href} className="border-t border-border first:border-t-0 lg:first:border-t">
                <Link
                  href={href}
                  className="group -mx-3 grid min-h-28 gap-4 rounded-xl px-3 py-6 transition-colors hover:bg-accent sm:grid-cols-[2.5rem_2.75rem_minmax(10rem,0.8fr)_minmax(0,1.2fr)_1.5rem] sm:items-start"
                >
                  <span className="pt-1 font-mono text-xs text-muted-foreground">{number}</span>
                  <span className="grid h-10 w-10 place-items-center rounded-full bg-muted text-foreground transition-colors group-hover:bg-background">
                    <Icon className="size-[18px]" />
                  </span>
                  <h3 className="font-display text-lg font-semibold leading-snug tracking-tight">
                    {title}
                  </h3>
                  <p className="text-[15px] leading-relaxed text-muted-foreground">{description}</p>
                  <span className="hidden pt-1 text-muted-foreground transition-transform group-hover:translate-x-0.5 group-hover:text-foreground sm:block">
                    <ArrowRight className="size-[18px]" />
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
