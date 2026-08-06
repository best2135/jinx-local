"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const LINKS = [
  { href: "/chat", label: "chat" },
  { href: "/image", label: "images" },
  { href: "/video", label: "video" },
  { href: "/archive", label: "archive" },
  { href: "/settings", label: "settings" },
] as const;

export function HeaderNav() {
  const pathname = usePathname();

  return (
    <nav
      aria-label="Primary"
      className="studio-nav hidden min-w-0 items-center gap-0.5 border-l border-rule pl-2 sm:flex"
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
              "studio-nav__link relative flex min-h-11 items-center rounded-lg px-2.5 text-[13px] font-medium whitespace-nowrap " +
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
