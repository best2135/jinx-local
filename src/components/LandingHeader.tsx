import Link from "next/link";

import { Logomark } from "@/components/Logomark";
import { ThemeToggle } from "@/components/ThemeToggle";
import { Button } from "@/components/ui/button";

const LINKS = [
  { href: "/chat", label: "Chat" },
  { href: "/image", label: "Images" },
  { href: "/video", label: "Video" },
] as const;

export function LandingHeader() {
  return (
    <header className="shrink-0 border-b border-border bg-background">
      <div className="mx-auto flex min-h-16 w-full max-w-[1400px] items-center gap-4 px-4 sm:px-7">
        <Link href="/" className="flex items-center gap-2 rounded-lg" aria-label="Jinx AI home">
          <span className="grid h-8 w-8 place-items-center rounded-lg text-foreground">
            <Logomark size={17} />
          </span>
          <span className="font-display text-[16px] font-semibold tracking-[-0.02em]">jinx ai</span>
        </Link>

        <nav aria-label="Primary" className="ml-2 hidden items-center gap-1 sm:flex">
          {LINKS.map((l) => (
            <Button key={l.href} asChild variant="ghost" size="sm" className="text-muted-foreground">
              <Link href={l.href}>{l.label}</Link>
            </Button>
          ))}
        </nav>

        <div className="ml-auto flex items-center gap-2">
          <ThemeToggle />
          <Button asChild size="sm">
            <Link href="/chat">Open Jinx</Link>
          </Button>
        </div>
      </div>
    </header>
  );
}
