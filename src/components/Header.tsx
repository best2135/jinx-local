import Link from "next/link";

import { HeaderNav } from "@/components/HeaderNav";
import { Logomark } from "@/components/Logomark";
import { SystemHealthWidget } from "@/components/SystemHealthWidget";
import { ThemeToggle } from "@/components/ThemeToggle";

export function Header() {
  return (
    <header className="app-header shrink-0 border-b border-rule bg-paper">
      <div className="flex min-h-12 w-full items-center gap-3 px-4 sm:px-6">
        <div className="flex min-w-0 flex-1 items-center gap-3">
          <Link
            href="/"
            className="app-wordmark group -ml-2 flex min-h-10 shrink-0 items-center gap-2 rounded-lg px-2 md:hidden"
            aria-label="Jinx AI home"
          >
            <span className="app-wordmark__badge grid h-8 w-8 shrink-0 place-items-center rounded-lg text-ink transition-colors">
              <Logomark size={16} />
            </span>
            <span className="whitespace-nowrap font-display text-[16px] font-semibold tracking-[-0.02em] underline-offset-4 group-hover:underline">
              jinx ai
            </span>
          </Link>

          <HeaderNav />

          <span className="app-header__context hidden items-center gap-2 md:inline-flex">
            <span aria-hidden className="app-header__context-mark" />
            local workspace
          </span>
        </div>

        <div className="flex shrink-0 items-center gap-3">
          <SystemHealthWidget />
          <span className="app-header__mode hidden items-center gap-2 sm:inline-flex">
            <span aria-hidden className="app-header__mode-dot" />
            local only
          </span>
          <ThemeToggle />
        </div>
      </div>
    </header>
  );
}
