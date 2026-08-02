import Link from "next/link";

import { HeaderNav } from "@/components/HeaderNav";
import { Logomark } from "@/components/Logomark";
import { ThemeToggle } from "@/components/ThemeToggle";

export function Header() {
  return (
    <header className="shrink-0 border-b border-rule bg-paper">
      <div className="mx-auto grid max-w-6xl grid-cols-[auto_1fr_auto] items-center gap-4 px-6 py-4">
        <Link href="/" className="flex items-center gap-2.5 justify-self-start">
          <span className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-ink text-paper">
            <Logomark size={17} />
          </span>
          <span className="font-display text-[17px] font-semibold tracking-tight whitespace-nowrap">
            jinx ai
          </span>
        </Link>

        <HeaderNav />

        <div className="flex items-center gap-2 justify-self-end">
          <ThemeToggle />
        </div>
      </div>
    </header>
  );
}
