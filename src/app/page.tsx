import Link from "next/link";
import { ArrowRight, Image as ImageIcon, MessageSquare, Video } from "lucide-react";

import { Logomark } from "@/components/Logomark";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";

function ChatPreview() {
  return (
    <Card role="group" aria-label="Example local chat" className="w-full max-w-sm">
      <CardHeader className="flex flex-row items-center justify-between border-b pb-4">
        <span className="font-mono text-xs uppercase tracking-wide text-muted-foreground">Chat</span>
        <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
          running locally
        </span>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="flex items-start gap-2">
          <span className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-muted text-foreground">
            <Logomark size={12} />
          </span>
          <p className="rounded-2xl rounded-tl-md bg-muted px-3.5 py-2 text-[13px] leading-snug">
            What can you do?
          </p>
        </div>
        <div className="flex justify-end">
          <p className="max-w-[85%] rounded-2xl rounded-tr-md bg-primary px-3.5 py-2 text-[13px] leading-snug text-primary-foreground">
            Chat, images, and video — on your own hardware.
          </p>
        </div>
      </CardContent>
    </Card>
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
    <div className="mx-auto flex w-full max-w-[1400px] flex-1 flex-col px-4 sm:px-7">
      <section className="grid flex-1 grid-cols-1 items-center gap-12 border-b border-border pt-12 pb-16 sm:pt-16 sm:pb-24 lg:grid-cols-12 lg:gap-16 lg:pt-20 lg:pb-28">
        <div className="flex flex-col gap-6 lg:col-span-7">
          <div className="flex flex-wrap items-center gap-3">
            <Badge variant="secondary">Private by default</Badge>
            <span className="inline-flex items-center gap-2 border-l border-border pl-3 text-xs text-muted-foreground">
              <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-muted-foreground/60" />
              ready on this machine
            </span>
          </div>
          <h1 className="max-w-[12ch] font-display text-[clamp(2.8rem,14vw,4.4rem)] leading-none font-semibold tracking-tight text-balance sm:max-w-2xl sm:text-5xl lg:text-6xl">
            Private AI, on your machine.
          </h1>
          <p className="max-w-lg text-lg leading-relaxed text-muted-foreground text-pretty">
            Chat with local models, create images, and queue video jobs from one
            focused workspace. You choose the model; your machine does the work.
          </p>

          <div className="flex flex-wrap gap-3">
            <Button asChild size="lg">
              <Link href="/chat">Open chat</Link>
            </Button>
            <Button asChild variant="outline" size="lg">
              <Link href="/image">Generate an image</Link>
            </Button>
            <Button asChild variant="outline" size="lg">
              <Link href="/video">Generate a video</Link>
            </Button>
          </div>

          <div className="flex flex-wrap items-center gap-4 border-t border-border pt-4 text-xs text-muted-foreground">
            <span className="font-mono uppercase tracking-wide">Ollama / ComfyUI / SQLite</span>
            <span>No account</span>
            <span>No cloud fallback</span>
          </div>
        </div>

        <div className="hidden justify-center lg:col-span-5 lg:flex lg:justify-end">
          <ChatPreview />
        </div>
      </section>

      <section
        aria-labelledby="capabilities-heading"
        className="grid gap-8 py-14 sm:py-16 lg:grid-cols-12 lg:gap-12"
      >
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
  );
}
