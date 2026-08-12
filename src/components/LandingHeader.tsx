import Link from "next/link";

import { Logomark } from "@/components/Logomark";
import { ThemeToggle } from "@/components/ThemeToggle";

export function LandingHeader() {
  return (
    <header className="landing-header shrink-0 border-b border-border-default">
      <div className="mx-auto flex h-14 w-full max-w-[1200px] items-center justify-between gap-4 px-4 sm:px-6">
        <Link href="/" aria-label="Jinx AI home" className="landing-brand flex min-h-10 items-center gap-2.5 rounded-md px-1">
          <span className="landing-brand__mark grid size-7 place-items-center rounded-md">
            <Logomark size={15} />
          </span>
          <span className="text-[14px] font-semibold tracking-[-0.02em]">jinx</span>
        </Link>

        <nav aria-label="Landing navigation" className="flex items-center gap-1 sm:gap-2">
          <Link href="/archive" className="landing-nav-link hidden min-h-10 items-center px-2 text-[13px] font-medium text-text-secondary sm:inline-flex">
            Archive
          </Link>
          <Link href="/settings" className="landing-nav-link hidden min-h-10 items-center px-2 text-[13px] font-medium text-text-secondary sm:inline-flex">
            Settings
          </Link>
          <Link href="/chat" className="btn btn--secondary btn--sm">
            Enter workspace
          </Link>
          <ThemeToggle />
        </nav>
      </div>
    </header>
  );
}
