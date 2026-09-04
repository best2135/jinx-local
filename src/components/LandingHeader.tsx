import Link from "next/link";

import { Logomark } from "@/components/Logomark";
import { Button } from "@/components/ui/button";

const NAV_ITEMS = [
  { label: "Chat", href: "/chat" },
  { label: "Image Studio", href: "/image" },
  { label: "Video Studio", href: "/video" },
  { label: "Archive", href: "/archive" },
] as const;

// Kept as a small compatibility header for the root shell. The acquisition
// page lives in site/; app navigation must point at real workspace routes.
export function LandingHeader() {
  return (
    <header className="relative z-50 shrink-0 bg-background px-3 pt-3 text-foreground sm:px-5 sm:pt-4">
      <nav
        aria-label="Workspace navigation"
        className="mx-auto flex min-h-14 w-full max-w-[1400px] items-center gap-5 rounded-2xl border border-border bg-background/90 px-4 shadow-sm backdrop-blur-xl sm:px-6"
      >
        <Link href="/chat" className="flex min-h-11 shrink-0 items-center gap-2 rounded-lg" aria-label="Jinx chat">
          <span className="grid size-8 place-items-center">
            <Logomark size={18} />
          </span>
          <span className="landing-display text-xl font-medium tracking-[-0.02em]">Jinx</span>
          <span className="font-mono text-[9px] text-muted-foreground">LOCAL</span>
        </Link>

        <div className="ml-auto hidden items-center gap-5 md:flex">
          {NAV_ITEMS.map(({ label, href }) => (
            <Link
              key={href}
              className="inline-flex min-h-11 items-center rounded-md text-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              href={href}
            >
              {label}
            </Link>
          ))}
        </div>

        <div className="ml-auto md:ml-2">
          <Button asChild size="sm" className="rounded-full px-5">
            <Link href="/chat">Open chat</Link>
          </Button>
        </div>
      </nav>
    </header>
  );
}
