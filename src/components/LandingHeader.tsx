import Link from "next/link";

import { Logomark } from "@/components/Logomark";
import { Button } from "@/components/ui/button";

// Deliberately theme-independent (always dark), not token-based — it sits
// directly on top of the hero band below it, matching the always-dark
// marketing chrome of the LM Studio / Gemini references. Every workspace
// route keeps the normal, theme-aware Header instead.
export function LandingHeader() {
  return (
    <header className="relative z-50 shrink-0 bg-[#f7f6f1] px-3 pt-3 text-[#171613] sm:px-5 sm:pt-4">
      <nav className="mx-auto flex min-h-14 w-full max-w-[1400px] items-center gap-5 rounded-2xl border border-black/8 bg-[#f7f6f1]/90 px-4 shadow-[0_10px_35px_rgba(31,29,24,0.08)] backdrop-blur-xl sm:px-6">
        <Link href="/" className="flex items-center gap-2 rounded-lg" aria-label="Jinx home">
          <span className="grid size-8 place-items-center">
            <Logomark size={18} />
          </span>
          <span className="landing-display text-xl tracking-[-0.02em]">Jinx</span>
          <span className="font-mono text-[9px] text-black/45">LOCAL</span>
        </Link>

        <div className="ml-auto hidden items-center gap-7 md:flex">
          <a className="text-sm text-black/55 transition-colors hover:text-black" href="#features">Features</a>
          <a className="text-sm text-black/55 transition-colors hover:text-black" href="#how-it-works">How it works</a>
          <a className="text-sm text-black/55 transition-colors hover:text-black" href="#privacy">Privacy</a>
        </div>

        <div className="ml-auto md:ml-2">
          <Button asChild size="sm" className="rounded-full bg-[#171613] px-5 text-[#f7f6f1] hover:bg-black">
            <Link href="/chat">Open Jinx</Link>
          </Button>
        </div>
      </nav>
    </header>
  );
}
