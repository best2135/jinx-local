"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const LINKS = [
  { href: "/chat", label: "Chat" },
  { href: "/image", label: "Images" },
  { href: "/video", label: "Video" },
  { href: "/archive", label: "Archive" },
  { href: "/settings", label: "Settings" },
] as const;

export function HeaderNav() {
  const pathname = usePathname();

  return (
    <nav
      aria-label="Primary"
      className="app-nav hidden min-w-0 items-center gap-0.5 border-l border-rule pl-3 sm:flex"
    >
      {LINKS.map((l) => {
        const active = pathname === l.href || pathname.startsWith(`${l.href}/`);
        return (
          <Link
            key={l.href}
            href={l.href}
            aria-current={active ? "page" : undefined}
            data-active={active ? "true" : "false"}
            className={
              "app-nav__link relative flex min-h-10 items-center rounded-lg px-3 text-[13px] font-medium whitespace-nowrap " +
              (active
                ? "text-ink after:absolute after:inset-x-2.5 after:bottom-1 after:h-0.5 after:rounded-full after:content-['']"
                : "text-ink-2 hover:bg-paper-2 hover:text-ink")
            }
          >
            {l.label}
          </Link>
        );
      })}
    </nav>
  );
}
