"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const LINKS = [
  { href: "/chat", label: "chat" },
  { href: "/image", label: "image gen" },
  { href: "/video", label: "video gen" },
  { href: "/archive", label: "archive" },
  { href: "/settings", label: "settings" },
] as const;

export function HeaderNav() {
  const pathname = usePathname();

  return (
    <nav className="hidden items-center gap-1 justify-self-center sm:flex">
      {LINKS.map((l) => {
        const active = pathname === l.href;
        return (
          <Link
            key={l.href}
            href={l.href}
            aria-current={active ? "page" : undefined}
            className={
              "rounded-full px-3.5 py-2 text-sm font-medium transition-colors " +
              (active ? "bg-paper-2 text-ink" : "text-ink-2 hover:bg-paper-2 hover:text-ink")
            }
          >
            {l.label}
          </Link>
        );
      })}
    </nav>
  );
}
