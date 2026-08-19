import Link from "next/link";

import { Logomark } from "@/components/Logomark";
import { ThemeToggle } from "@/components/ThemeToggle";
import { Button } from "@/components/ui/button";

const LINKS = [
  { href: "/chat", label: "Chat" },
  { href: "/image", label: "Images" },
  { href: "/video", label: "Video" },
] as const;

// Deliberately theme-independent (always dark), not token-based — it sits
// directly on top of the hero band below it, matching the always-dark
// marketing chrome of the LM Studio / Gemini references. Every workspace
// route keeps the normal, theme-aware Header instead.
export function LandingHeader() {
  return (
    <header className="shrink-0 border-b border-white/10 bg-neutral-950">
      <div className="mx-auto flex min-h-16 w-full max-w-[1400px] items-center gap-4 px-4 sm:px-7">
        <Link href="/" className="flex items-center gap-2 rounded-lg text-white" aria-label="Jinx AI home">
          <span className="grid h-8 w-8 place-items-center rounded-lg">
            <Logomark size={17} />
          </span>
          <span className="font-display text-[16px] font-semibold tracking-[-0.02em]">jinx ai</span>
        </Link>

        <nav aria-label="Primary" className="ml-2 hidden items-center gap-1 sm:flex">
          {LINKS.map((l) => (
            <Button
              key={l.href}
              asChild
              variant="ghost"
              size="sm"
              className="text-white/70 hover:bg-white/10 hover:text-white"
            >
              <Link href={l.href}>{l.label}</Link>
            </Button>
          ))}
        </nav>

        <div className="ml-auto flex items-center gap-2">
          <ThemeToggle className="text-white/70 hover:bg-white/10 hover:text-white" />
          <Button asChild size="sm">
            <Link href="/chat">Open Jinx</Link>
          </Button>
        </div>
      </div>
    </header>
  );
}
