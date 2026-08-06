import Link from "next/link";

import { HeaderNav } from "@/components/HeaderNav";
import { Logomark } from "@/components/Logomark";
import { ThemeToggle } from "@/components/ThemeToggle";

export function Header() {
  return (
    <header className="studio-header shrink-0 border-b border-rule bg-paper">
      <div className="mx-auto flex min-h-16 max-w-6xl items-center gap-2 px-4 sm:gap-4 sm:px-6">
        <div className="flex min-w-0 flex-1 items-center gap-2 sm:gap-4">
          <Link
            href="/"
            className="studio-wordmark group -ml-2 flex min-h-11 shrink-0 items-center gap-2.5 rounded-xl px-2 transition-colors hover:bg-paper-2"
            aria-label="Jinx AI home"
          >
            <span className="studio-wordmark__badge grid h-9 w-9 shrink-0 place-items-center rounded-[14px] text-ink transition-colors">
              <Logomark size={17} />
            </span>
            <span className="whitespace-nowrap font-display text-[17px] font-semibold tracking-tight underline-offset-4 group-hover:underline">
              jinx ai
            </span>
          </Link>

          <HeaderNav />
        </div>

        <div className="flex shrink-0 items-center">
          <ThemeToggle />
        </div>
      </div>
    </header>
  );
}
