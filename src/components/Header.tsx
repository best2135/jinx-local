import Link from "next/link";

import { HeaderNav } from "@/components/HeaderNav";
import { HeaderRouteContext } from "@/components/HeaderRouteContext";
import { Logomark } from "@/components/Logomark";
import { ThemeToggle } from "@/components/ThemeToggle";

export function Header() {
  return (
    <header className="app-header shrink-0 border-b border-border-default">
      <div className="flex h-11 w-full items-center gap-3 px-3 sm:px-4">
        <div className="flex min-w-0 flex-1 items-center gap-3">
          <Link
            href="/"
            className="app-wordmark group -ml-1 flex min-h-10 shrink-0 items-center gap-2 rounded-md px-1 xl:hidden"
            aria-label="Jinx AI home"
          >
            <span className="app-wordmark__badge grid h-8 w-8 shrink-0 place-items-center rounded-md transition-colors">
              <Logomark size={16} />
            </span>
            <span className="whitespace-nowrap font-display text-[16px] font-semibold tracking-[-0.02em] underline-offset-4 group-hover:underline">
              jinx ai
            </span>
          </Link>

          <HeaderNav />

          <HeaderRouteContext />
        </div>

        <div className="flex shrink-0 items-center gap-3">
          <span className="app-header__mode hidden items-center gap-2 sm:inline-flex" title="Inference stays on this computer">
            <span aria-hidden className="app-header__mode-dot" />
            Local runtime
          </span>
          <ThemeToggle />
        </div>
      </div>
    </header>
  );
}
