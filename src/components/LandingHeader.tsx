import Link from "next/link";

import { Logomark } from "@/components/Logomark";
import { Button } from "@/components/ui/button";

export function LandingHeader() {
  return (
    <header className="relative z-50 shrink-0 bg-background px-3 pt-3 text-foreground sm:px-5 sm:pt-4">
      <nav className="mx-auto flex min-h-14 w-full max-w-[1400px] items-center gap-5 rounded-2xl border border-border bg-background/90 px-4 shadow-sm backdrop-blur-xl sm:px-6">
        <Link href="/" className="flex items-center gap-2 rounded-lg" aria-label="Jinx home">
          <span className="grid size-8 place-items-center">
            <Logomark size={18} />
          </span>
          <span className="landing-display text-xl font-medium tracking-[-0.02em]">Jinx</span>
          <span className="font-mono text-[9px] text-muted-foreground">LOCAL</span>
        </Link>

        <div className="ml-auto hidden items-center gap-7 md:flex">
          <a className="text-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" href="#product">Product</a>
          <a className="text-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" href="#how-it-works">How it works</a>
          <a className="text-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" href="#privacy">Privacy</a>
        </div>

        <div className="ml-auto md:ml-2">
          <Button asChild size="sm" className="rounded-full px-5">
            <a href="#self-hosted">Self-host Jinx</a>
          </Button>
        </div>
      </nav>
    </header>
  );
}
