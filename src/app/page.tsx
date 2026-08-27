import Link from "next/link";
import {
  Archive,
  ArrowRight,
  Code2,
  Cpu,
  Database,
  Image as ImageIcon,
  MessageSquare,
  MonitorSmartphone,
  Settings,
  ShieldCheck,
  Video,
  Workflow,
} from "lucide-react";

import { GenerativeOrb } from "@/components/landing/GenerativeOrb";
import { RotatingWord } from "@/components/landing/RotatingWord";
import { Logomark } from "@/components/Logomark";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const RAIL_ICONS = [MessageSquare, ImageIcon, Video, Archive, Code2] as const;

const CAPABILITIES = [
  {
    href: "/chat",
    number: "01",
    title: "Conversation that stays with you",
    description: "Choose an installed Ollama model per conversation and keep prompts, context, and character memory on your own machine.",
    Icon: MessageSquare,
    className: "lg:col-span-7",
  },
  {
    href: "/image",
    number: "02",
    title: "Local image generation",
    description: "Drive ComfyUI models and compatible LoRA stacks from one focused studio, without handing prompts to a hosted image API.",
    Icon: ImageIcon,
    className: "lg:col-span-5",
  },
  {
    href: "/video",
    number: "03",
    title: "Video on your GPU",
    description: "Queue text-to-video and image-to-video work, leave it rendering, and return when the local job is ready.",
    Icon: Video,
    className: "lg:col-span-5",
  },
  {
    href: "/code",
    number: "04",
    title: "A workspace for real projects",
    description: "Explore files, run a terminal, and review proposed edits before they become part of your codebase.",
    Icon: Code2,
    className: "lg:col-span-7",
  },
  {
    href: "/archive",
    number: "05",
    title: "Every generation, organized",
    description: "Review, reuse, upscale, animate, share, or remove your local image and video history.",
    Icon: Archive,
    className: "lg:col-span-6",
  },
  {
    href: "/settings",
    number: "06",
    title: "Your stack, your defaults",
    description: "Manage installed models, LoRAs, paired devices, assistant behavior, and system health from one place.",
    Icon: Settings,
    className: "lg:col-span-6",
  },
] as const;

const WORKFLOW_STEPS = [
  {
    number: "I",
    title: "Connect your machine",
    description: "Run Jinx Local beside Ollama and ComfyUI, then pair your phone with a short-lived device code.",
  },
  {
    number: "II",
    title: "Choose the right model",
    description: "Pick the local chat, image, video, and LoRA tools that fit the work in front of you.",
  },
  {
    number: "III",
    title: "Create, leave, return",
    description: "Long generations continue on the host while the archive keeps completed work ready on desktop or mobile.",
  },
] as const;

const LOCAL_STACK = [
  { label: "Ollama", detail: "Local conversation", Icon: MessageSquare },
  { label: "ComfyUI", detail: "Image and video", Icon: Workflow },
  { label: "SQLite", detail: "Private history", Icon: Database },
  { label: "Device tokens", detail: "Paired mobile access", Icon: MonitorSmartphone },
] as const;

const PRIVACY_FEATURES = [
  { Icon: ShieldCheck, title: "Local inference", description: "Chat, image, and video model calls resolve against services running on your host." },
  { Icon: Cpu, title: "Hardware you control", description: "GPU memory, model availability, and generation jobs remain visible and manageable locally." },
  { Icon: Database, title: "Private archive", description: "Generation history and conversation state live in your own SQLite database and files." },
  { Icon: MonitorSmartphone, title: "Scoped phone access", description: "A paired phone receives its own revocable device token instead of your server secret." },
] as const;

function AppPreviewFrame() {
  return (
    <div
      role="img"
      aria-label="Preview of the Jinx chat workspace"
      className="overflow-hidden rounded-[1.75rem] border border-black/10 bg-white shadow-[0_40px_100px_rgba(42,38,28,0.14)]"
    >
      <div className="flex items-center gap-1.5 border-b border-neutral-200 bg-neutral-50 px-4 py-3">
        <span aria-hidden className="size-2.5 rounded-full bg-neutral-300" />
        <span aria-hidden className="size-2.5 rounded-full bg-neutral-300" />
        <span aria-hidden className="size-2.5 rounded-full bg-neutral-800" />
        <span className="ml-3 font-mono text-[11px] text-neutral-500">jinx-local / chat</span>
      </div>
      <div className="flex h-[20rem] sm:h-[25rem]">
        <div className="hidden w-16 shrink-0 flex-col items-center gap-3 border-r border-neutral-200 bg-neutral-50 py-4 sm:flex">
          {RAIL_ICONS.map((Icon, index) => (
            <span
              key={index}
              className={cn(
                "grid size-9 place-items-center rounded-lg",
                index === 0 ? "bg-neutral-900 text-white" : "text-neutral-400",
              )}
            >
              <Icon className="size-[17px]" />
            </span>
          ))}
        </div>
        <div className="flex flex-1 flex-col gap-4 p-5 sm:p-7">
          <div className="flex items-start gap-2">
            <span className="grid size-8 shrink-0 place-items-center rounded-full bg-neutral-100 text-neutral-900">
              <Logomark size={15} />
            </span>
            <p className="max-w-[85%] rounded-2xl rounded-tl-md bg-neutral-100 px-4 py-2.5 text-sm leading-relaxed text-neutral-900">
              Your GPU is ready. What should we make?
            </p>
          </div>
          <div className="flex justify-end">
            <p className="max-w-[82%] rounded-2xl rounded-tr-md bg-neutral-900 px-4 py-2.5 text-sm leading-relaxed text-white">
              Create a cinematic image, then keep it in my local archive.
            </p>
          </div>
          <div className="grid max-w-sm grid-cols-3 gap-2 text-[11px] text-neutral-500">
            <span className="rounded-lg bg-neutral-50 px-3 py-2">Model ready</span>
            <span className="rounded-lg bg-neutral-50 px-3 py-2">LoRA optional</span>
            <span className="rounded-lg bg-neutral-50 px-3 py-2">Local only</span>
          </div>
          <div className="mt-auto flex items-center justify-between rounded-xl border border-neutral-200 bg-white px-4 py-3 text-sm text-neutral-400">
            <span>Message Jinx…</span>
            <span className="grid size-8 place-items-center rounded-full bg-neutral-900 text-white">
              <ArrowRight className="size-4" />
            </span>
          </div>
        </div>
      </div>
    </div>
  );
}

export default function Home() {
  return (
    <div className="bg-[#f7f6f1] text-[#171613]">
      <section className="landing-grid relative min-h-[calc(100dvh-4.5rem)] overflow-hidden border-b border-black/10">
        <div className="relative mx-auto grid min-h-[calc(100dvh-4.5rem)] w-full max-w-[1400px] items-center gap-8 px-5 py-16 sm:px-8 lg:grid-cols-[1.08fr_0.92fr] lg:px-12 lg:py-24">
          <div className="relative z-10 max-w-4xl">
            <p className="mb-8 flex items-center gap-3 font-mono text-[11px] uppercase tracking-[0.15em] text-black/48">
              <span aria-hidden className="h-px w-8 bg-black/30" />
              private AI for everyday work
            </p>

            <h1 className="landing-display text-[clamp(4.25rem,10.5vw,9.5rem)] leading-[0.82] tracking-[-0.055em]">
              <span className="sr-only">Private AI to think, create, code, and ship.</span>
              <span aria-hidden className="block">Private AI,</span>
              <span aria-hidden className="block">to <RotatingWord /></span>
            </h1>

            <div className="mt-12 grid max-w-4xl items-end gap-8 md:grid-cols-[minmax(0,1fr)_auto]">
              <p className="max-w-xl text-lg leading-relaxed text-black/58 sm:text-xl">
                Chat, create images and video, work with code, and keep the entire inference path on hardware you control.
              </p>
              <div className="flex flex-wrap gap-3">
                <Button asChild size="lg" className="h-13 rounded-full bg-[#171613] px-7 text-[#f7f6f1] hover:bg-black">
                  <Link href="/chat">Open Jinx <ArrowRight className="size-4" /></Link>
                </Button>
                <Button asChild size="lg" variant="outline" className="h-13 rounded-full border-black/15 bg-transparent px-7 hover:bg-black/5">
                  <a href="#how-it-works">See how it works</a>
                </Button>
              </div>
            </div>
          </div>

          <div className="pointer-events-none absolute -right-[18%] top-[8%] h-[72%] w-[72%] opacity-70 sm:-right-[8%] lg:relative lg:right-auto lg:top-auto lg:h-[min(70vw,46rem)] lg:w-full lg:opacity-100">
            <GenerativeOrb />
          </div>

          <div className="relative z-10 col-span-full grid grid-cols-2 gap-px border-y border-black/10 bg-black/10 sm:grid-cols-4">
            {[
              ["100%", "local inference"],
              ["0", "cloud model APIs"],
              ["4", "creative workspaces"],
              ["1", "private machine"],
            ].map(([value, label]) => (
              <div key={label} className="bg-[#f7f6f1] px-4 py-5 sm:px-6">
                <span className="landing-display text-3xl sm:text-4xl">{value}</span>
                <span className="ml-3 text-xs text-black/48">{label}</span>
              </div>
            ))}
          </div>
        </div>
      </section>

      <section className="landing-deferred mx-auto w-full max-w-[1180px] px-5 py-20 sm:px-8 sm:py-28">
        <div className="mb-10 flex items-end justify-between gap-6">
          <div>
            <p className="mb-3 font-mono text-[11px] uppercase tracking-[0.14em] text-black/45">The real workspace</p>
            <h2 className="landing-display max-w-2xl text-4xl leading-none tracking-[-0.035em] sm:text-6xl">One calm surface for the models you already run.</h2>
          </div>
          <Link className="hidden items-center gap-2 text-sm font-medium hover:underline sm:flex" href="/chat">
            Enter workspace <ArrowRight className="size-4" />
          </Link>
        </div>
        <AppPreviewFrame />
      </section>

      <section id="features" className="landing-deferred scroll-mt-24 border-y border-black/10 bg-[#eeece5] py-24 sm:py-32">
        <div className="mx-auto w-full max-w-[1400px] px-5 sm:px-8 lg:px-12">
          <div className="mb-14 max-w-3xl">
            <p className="mb-4 font-mono text-[11px] uppercase tracking-[0.14em] text-black/45">Capabilities</p>
            <h2 className="landing-display text-5xl leading-[0.92] tracking-[-0.04em] sm:text-7xl">Everything you need.<br /><span className="text-black/35">Nothing sent away.</span></h2>
          </div>

          <ol className="grid gap-3 lg:grid-cols-12">
            {CAPABILITIES.map(({ href, number, title, description, Icon, className }) => (
              <li key={href} className={className}>
                <Link className="group flex min-h-64 flex-col border border-black/10 bg-[#f7f6f1] p-6 transition-[transform,background-color] duration-300 hover:-translate-y-1 hover:bg-white sm:p-8" href={href}>
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-xs text-black/40">{number}</span>
                    <Icon className="size-5 text-black/55 transition-transform duration-300 group-hover:rotate-[-5deg] group-hover:scale-110" />
                  </div>
                  <h3 className="landing-display mt-10 max-w-xl text-3xl leading-none tracking-[-0.025em] sm:text-4xl">{title}</h3>
                  <p className="mt-4 max-w-xl text-sm leading-relaxed text-black/52 sm:text-base">{description}</p>
                  <span className="mt-auto flex items-center gap-2 pt-8 text-sm font-medium">
                    Explore <ArrowRight className="size-4 transition-transform group-hover:translate-x-1" />
                  </span>
                </Link>
              </li>
            ))}
          </ol>
        </div>
      </section>

      <section id="how-it-works" className="landing-deferred scroll-mt-24 bg-[#151411] py-24 text-[#f4f1e9] sm:py-32">
        <div className="mx-auto grid w-full max-w-[1400px] gap-14 px-5 sm:px-8 lg:grid-cols-[1fr_0.9fr] lg:px-12">
          <div>
            <p className="mb-4 font-mono text-[11px] uppercase tracking-[0.14em] text-white/40">How it works</p>
            <h2 className="landing-display max-w-3xl text-5xl leading-[0.9] tracking-[-0.04em] sm:text-7xl">Three steps.<br /><span className="text-white/35">One local loop.</span></h2>
            <div className="mt-14 divide-y divide-white/10 border-y border-white/10">
              {WORKFLOW_STEPS.map((step, index) => (
                <article key={step.number} className="group grid grid-cols-[2rem_1fr] gap-4 py-7 sm:grid-cols-[3rem_1fr]">
                  <span className="landing-display text-2xl text-white/28 transition-colors group-hover:text-white">{step.number}</span>
                  <div>
                    <h3 className="landing-display text-2xl sm:text-3xl">{step.title}</h3>
                    <p className="mt-2 max-w-xl text-sm leading-relaxed text-white/48 sm:text-base">{step.description}</p>
                  </div>
                  {index === WORKFLOW_STEPS.length - 1 ? <span className="col-start-2 mt-2 h-px w-full bg-white/70" /> : null}
                </article>
              ))}
            </div>
          </div>

          <div className="self-end border border-white/12 bg-black/20">
            <div className="flex items-center justify-between border-b border-white/10 px-5 py-4 font-mono text-[11px] text-white/42">
              <span>jinx.local</span>
              <span className="flex items-center gap-2"><span className="size-1.5 rounded-full bg-emerald-400" />ready</span>
            </div>
            <pre className="overflow-x-auto p-6 font-mono text-xs leading-7 text-white/62 sm:p-8 sm:text-sm">
              <code>{`host:      your machine\nchat:      ollama / ready\nimages:    comfyui / ready\nvideo:     comfyui / ready\narchive:   sqlite / local\nmobile:    paired device token`}</code>
            </pre>
          </div>
        </div>
      </section>

      <section className="landing-deferred border-b border-black/10 py-24 sm:py-32">
        <div className="mx-auto w-full max-w-[1400px] px-5 sm:px-8 lg:px-12">
          <div className="grid gap-10 lg:grid-cols-[0.8fr_1.2fr] lg:items-end">
            <div>
              <p className="mb-4 font-mono text-[11px] uppercase tracking-[0.14em] text-black/45">Local stack</p>
              <h2 className="landing-display text-5xl leading-[0.9] tracking-[-0.04em] sm:text-7xl">Built around<br />what you run.</h2>
              <p className="mt-6 max-w-md text-base leading-relaxed text-black/52">Jinx is the interface and coordination layer. Your models, generations, and history stay with the services on your host.</p>
            </div>
            <div className="grid gap-px bg-black/10 sm:grid-cols-2">
              {LOCAL_STACK.map(({ label, detail, Icon }) => (
                <div key={label} className="flex min-h-36 items-end justify-between bg-[#f7f6f1] p-6 transition-colors hover:bg-white">
                  <div>
                    <p className="landing-display text-2xl">{label}</p>
                    <p className="mt-1 text-sm text-black/45">{detail}</p>
                  </div>
                  <Icon className="size-5 text-black/40" />
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>

      <section id="privacy" className="landing-deferred scroll-mt-24 py-24 sm:py-32">
        <div className="mx-auto grid w-full max-w-[1400px] gap-12 px-5 sm:px-8 lg:grid-cols-[1.05fr_0.95fr] lg:px-12">
          <div>
            <p className="mb-4 font-mono text-[11px] uppercase tracking-[0.14em] text-black/45">Privacy</p>
            <h2 className="landing-display text-5xl leading-[0.9] tracking-[-0.04em] sm:text-7xl">Your prompts are<br /><span className="text-black/35">not the product.</span></h2>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            {PRIVACY_FEATURES.map(({ Icon, title, description }) => (
              <article key={title} className="border border-black/10 p-6">
                <Icon className="size-5 text-black/45" />
                <h3 className="landing-display mt-8 text-2xl">{title}</h3>
                <p className="mt-3 text-sm leading-relaxed text-black/50">{description}</p>
              </article>
            ))}
          </div>
        </div>
      </section>

      <section className="landing-deferred px-3 pb-3 sm:px-5 sm:pb-5">
        <div className="landing-grid-dark mx-auto flex min-h-[32rem] max-w-[1400px] flex-col items-center justify-center rounded-[2rem] bg-[#151411] px-5 py-20 text-center text-[#f4f1e9]">
          <Logomark size={34} />
          <h2 className="landing-display mt-8 max-w-4xl text-5xl leading-[0.9] tracking-[-0.04em] sm:text-8xl">Ready when your machine is.</h2>
          <p className="mt-6 max-w-lg text-base leading-relaxed text-white/48 sm:text-lg">Open the local workspace and start with the models already installed on your system.</p>
          <div className="mt-9 flex flex-wrap justify-center gap-3">
            <Button asChild size="lg" className="h-13 rounded-full bg-[#f4f1e9] px-7 text-[#151411] hover:bg-white">
              <Link href="/chat">Open Jinx <ArrowRight className="size-4" /></Link>
            </Button>
            <Button asChild size="lg" variant="outline" className="h-13 rounded-full border-white/16 bg-transparent px-7 text-white hover:bg-white/8 hover:text-white">
              <Link href="/settings">Manage local stack</Link>
            </Button>
          </div>
        </div>
      </section>

      <footer className="mx-auto flex w-full max-w-[1400px] flex-col gap-5 px-5 py-10 text-sm text-black/45 sm:flex-row sm:items-center sm:px-8 lg:px-12">
        <div className="flex items-center gap-2 text-[#171613]"><Logomark size={15} /><span className="landing-display text-lg">Jinx</span></div>
        <p className="sm:ml-auto">Local-first chat, image, video, and code.</p>
        <Link className="font-medium text-[#171613] hover:underline" href="/settings">Settings</Link>
      </footer>
    </div>
  );
}
