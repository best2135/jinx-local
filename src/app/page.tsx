import Image from "next/image";
import {
  ArrowRight,
  ArrowUpRight,
  Check,
  Code2,
  Cpu,
  Download,
  HardDrive,
  Image as ImageIcon,
  MessageSquare,
} from "lucide-react";

import { Logomark } from "@/components/Logomark";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const SELF_HOST_URL = "https://github.com/best2135/jinx-local#install-the-self-hosted-edition";

const WORKSPACES = [
  {
    name: "Chat",
    status: "Desktop beta",
    description: "Talk to local Ollama models with conversations, characters, and history that stay on your machine.",
    Icon: MessageSquare,
  },
  {
    name: "Studio",
    status: "Desktop beta",
    description: "Create images with ComfyUI, compatible LoRAs, and durable jobs you can leave rendering.",
    Icon: ImageIcon,
  },
  {
    name: "Code",
    status: "Self-hosted edition",
    description: "Explore projects, review proposed edits, and use a local terminal when you choose the advanced setup.",
    Icon: Code2,
  },
] as const;

const SETUP_STEPS = [
  {
    number: "01",
    title: "Install the local stack",
    description: "Run Jinx beside Ollama and ComfyUI with the supported Docker Compose setup.",
  },
  {
    number: "02",
    title: "Choose your models",
    description: "Keep model downloads explicit. See each source, license, storage cost, and hardware fit before installing.",
  },
  {
    number: "03",
    title: "Make something and return",
    description: "Long jobs continue on your machine while the archive keeps the result ready for the next session.",
  },
] as const;

const LOCAL_FACTS = [
  {
    label: "Inference",
    value: "Runs on your hardware",
    description: "Chat and creation use local services. There is no cloud inference fallback.",
    Icon: Cpu,
  },
  {
    label: "Models",
    value: "Installed by choice",
    description: "Downloads are visible operations, with source and licensing information before you commit storage.",
    Icon: Download,
  },
  {
    label: "Archive",
    value: "Kept with your data",
    description: "Prompts, generations, and history live in the SQLite database and files you control.",
    Icon: HardDrive,
  },
] as const;

function ProductImage({
  src,
  alt,
  sizes,
  className = "",
}: {
  src: string;
  alt: string;
  sizes: string;
  className?: string;
}) {
  return (
    <div className={cn("relative overflow-hidden rounded-[1.25rem] border border-border bg-muted", className)}>
      <Image src={src} alt={alt} fill sizes={sizes} className="object-cover" />
    </div>
  );
}

export default function Home() {
  return (
    <div className="landing-page bg-background text-foreground">
      <section className="landing-grid border-b border-border">
        <div className="mx-auto grid min-h-[calc(100dvh-5rem)] w-full max-w-[1400px] items-center gap-12 px-5 py-14 sm:px-8 sm:py-20 lg:grid-cols-[0.9fr_1.1fr] lg:gap-20 lg:px-12 lg:py-24">
          <div className="landing-reveal max-w-2xl">
            <p className="mb-7 flex items-center gap-3 font-mono text-[11px] uppercase tracking-[0.18em] text-muted-foreground">
              <span aria-hidden className="h-px w-8 bg-foreground" />
              Local-first AI workspace
            </p>
            <h1 className="landing-display max-w-[16ch] text-[clamp(3.8rem,8vw,7.6rem)] font-medium leading-[0.9] tracking-[-0.065em]">
              <span className="block">Private AI for</span>
              <span className="block">chat and creation.</span>
            </h1>
            <p className="mt-8 max-w-xl text-base leading-relaxed text-muted-foreground sm:text-lg">
              Jinx brings local models, creative tools, and your archive into one calm workspace on your own machine.
            </p>
            <div className="mt-9 flex flex-wrap items-center gap-4">
              <Button asChild size="lg" className="h-12 rounded-full px-6">
                <a href={SELF_HOST_URL} target="_blank" rel="noreferrer">
                  Self-host Jinx <ArrowUpRight className="size-4" />
                </a>
              </Button>
              <a className="inline-flex min-h-11 items-center gap-2 rounded-full px-2 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" href="#product">
                See the workspace <ArrowRight className="size-4" />
              </a>
            </div>
            <p className="mt-7 max-w-md border-l-2 border-border pl-4 text-sm leading-relaxed text-muted-foreground">
              Windows desktop is in development. There is no desktop installer to download yet.
            </p>
          </div>

          <div className="landing-reveal landing-reveal-delay relative min-h-[22rem] sm:min-h-[30rem] lg:min-h-[min(70vh,42rem)]">
            <ProductImage
              src="/landing/jinx-workstation.png"
              alt="A desktop workstation with a monitor, compact computer, keyboard, and a single blue status light"
              sizes="(min-width: 1024px) 58vw, 100vw"
              className="absolute inset-0 h-full w-full"
            />
            <div className="absolute bottom-5 left-5 right-5 flex items-end justify-between gap-4 rounded-xl border border-white/20 bg-black/65 p-4 text-white backdrop-blur-sm sm:bottom-7 sm:left-7 sm:right-7 sm:p-5">
              <div>
                <p className="font-mono text-[10px] text-white/60">The local loop</p>
                <p className="mt-1 text-sm text-white/90">Your machine, your models, your work.</p>
              </div>
              <span aria-hidden className="mb-1 size-2 rounded-full bg-sky-400 shadow-[0_0_0_4px_rgb(56_189_248_/_0.15)]" />
            </div>
          </div>
        </div>
      </section>

      <section id="product" className="scroll-mt-20 border-b border-border">
        <div className="mx-auto grid w-full max-w-[1400px] gap-10 px-5 py-20 sm:px-8 sm:py-28 lg:grid-cols-[0.82fr_1.18fr] lg:gap-20 lg:px-12">
          <div>
            <h2 className="landing-display max-w-xl text-4xl font-medium leading-[0.95] tracking-[-0.05em] sm:text-6xl">
              One surface for the work that stays local.
            </h2>
            <p className="mt-6 max-w-md text-base leading-relaxed text-muted-foreground">
              The first desktop beta focuses on the core local-AI loop: conversation, creation, and a dependable archive.
            </p>
          </div>

          <div className="divide-y divide-border border-y border-border">
            {WORKSPACES.map(({ name, status, description, Icon }) => (
              <article key={name} className="grid gap-5 py-7 sm:grid-cols-[9rem_1fr_auto] sm:items-start sm:gap-8">
                <div className="flex items-center gap-3">
                  <span className="grid size-9 place-items-center rounded-lg border border-border bg-muted text-foreground">
                    <Icon className="size-4" aria-hidden />
                  </span>
                  <h3 className="text-lg font-medium tracking-[-0.02em]">{name}</h3>
                </div>
                <p className="max-w-xl text-sm leading-relaxed text-muted-foreground">{description}</p>
                <span className="font-mono text-[10px] text-muted-foreground sm:pt-1">{status}</span>
              </article>
            ))}
          </div>
        </div>
      </section>

      <section className="border-b border-border bg-muted/35">
        <div className="mx-auto grid w-full max-w-[1400px] gap-12 px-5 py-20 sm:px-8 sm:py-28 lg:grid-cols-[1fr_0.82fr] lg:items-center lg:gap-20 lg:px-12">
          <ProductImage
            src="/landing/jinx-studio-materials.png"
            alt="Monochrome art studies, material swatches, and a graphics card arranged on a cool grey desk"
            sizes="(min-width: 1024px) 48vw, 100vw"
            className="aspect-[4/5] w-full max-w-xl"
          />
          <div>
            <h2 className="landing-display max-w-xl text-4xl font-medium leading-[0.95] tracking-[-0.05em] sm:text-6xl">
              Prompt, render, keep going.
            </h2>
            <p className="mt-6 max-w-lg text-base leading-relaxed text-muted-foreground">
              Chat with an installed model, move into Studio when an idea needs an image, and find the finished work in your archive.
            </p>
            <ul className="mt-8 space-y-3 text-sm text-muted-foreground">
              {["Local jobs with visible progress", "Image generation with compatible LoRAs", "History you can review, reuse, or remove"].map((item) => (
                <li key={item} className="flex items-start gap-3">
                  <Check className="mt-0.5 size-4 shrink-0 text-foreground" aria-hidden />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </section>

      <section id="how-it-works" className="scroll-mt-20 border-b border-border">
        <div className="mx-auto grid w-full max-w-[1400px] gap-14 px-5 py-20 sm:px-8 sm:py-28 lg:grid-cols-[0.8fr_1.2fr] lg:gap-24 lg:px-12">
          <div>
            <h2 className="landing-display max-w-md text-4xl font-medium leading-[0.95] tracking-[-0.05em] sm:text-6xl">A clear path from setup to making.</h2>
          </div>
          <ol className="divide-y divide-border border-y border-border">
            {SETUP_STEPS.map(({ number, title, description }) => (
              <li key={number} className="grid gap-4 py-7 sm:grid-cols-[3.5rem_1fr] sm:gap-7">
                <span className="font-mono text-sm text-muted-foreground">{number}</span>
                <div>
                  <h3 className="text-xl font-medium tracking-[-0.025em]">{title}</h3>
                  <p className="mt-2 max-w-xl text-sm leading-relaxed text-muted-foreground">{description}</p>
                </div>
              </li>
            ))}
          </ol>
        </div>
      </section>

      <section id="privacy" className="scroll-mt-20 border-b border-border">
        <div className="mx-auto w-full max-w-[1400px] px-5 py-20 sm:px-8 sm:py-28 lg:px-12">
          <div className="max-w-3xl">
            <h2 className="landing-display text-4xl font-medium leading-[0.95] tracking-[-0.05em] sm:text-6xl">Your prompts are not the product.</h2>
            <p className="mt-6 max-w-2xl text-base leading-relaxed text-muted-foreground">Jinx keeps inference and user-content processing on your host. Network access is an explicit choice for optional search, public-page reading, and enabled MCP tools.</p>
          </div>
          <div className="mt-14 grid gap-px border border-border bg-border sm:grid-cols-3">
            {LOCAL_FACTS.map(({ label, value, description, Icon }) => (
              <article key={label} className="bg-background p-6 sm:p-8">
                <div className="flex items-center justify-between gap-4">
                  <span className="font-mono text-[10px] text-muted-foreground">{label}</span>
                  <Icon className="size-4 text-muted-foreground" aria-hidden />
                </div>
                <h3 className="mt-9 text-lg font-medium tracking-[-0.02em]">{value}</h3>
                <p className="mt-3 text-sm leading-relaxed text-muted-foreground">{description}</p>
              </article>
            ))}
          </div>
        </div>
      </section>

      <section id="self-hosted" className="scroll-mt-20 border-b border-border bg-primary text-primary-foreground">
        <div className="mx-auto grid w-full max-w-[1400px] gap-10 px-5 py-20 sm:px-8 sm:py-28 lg:grid-cols-[1fr_auto] lg:items-end lg:px-12">
          <div>
            <div className="flex items-center gap-3 text-sm text-primary-foreground/65">
              <Logomark size={16} />
              Available today
            </div>
            <h2 className="landing-display mt-6 max-w-3xl text-4xl font-medium leading-[0.95] tracking-[-0.05em] sm:text-6xl">Start with the self-hosted edition.</h2>
            <p className="mt-6 max-w-xl text-base leading-relaxed text-primary-foreground/65">Docker Compose is the supported path today. The signed Windows desktop edition is planned, but its installer is not available yet.</p>
          </div>
          <Button asChild size="lg" variant="secondary" className="h-12 w-fit rounded-full px-6">
            <a href={SELF_HOST_URL} target="_blank" rel="noreferrer">
              Read the install guide <ArrowUpRight className="size-4" />
            </a>
          </Button>
        </div>
      </section>

      <footer className="mx-auto flex w-full max-w-[1400px] flex-col gap-6 px-5 py-10 text-sm text-muted-foreground sm:flex-row sm:items-center sm:px-8 lg:px-12">
        <div className="flex items-center gap-2 text-foreground">
          <Logomark size={16} />
          <span className="landing-display text-lg font-medium">Jinx</span>
        </div>
        <p className="sm:ml-auto">Private AI for chat and creation.</p>
        <a className="inline-flex items-center gap-1 font-medium text-foreground transition-colors hover:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" href={SELF_HOST_URL} target="_blank" rel="noreferrer">
          GitHub <ArrowUpRight className="size-3.5" />
        </a>
      </footer>
    </div>
  );
}
