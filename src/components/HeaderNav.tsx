"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { Button } from "@/components/ui/button";

const LINKS = [
  { href: "/chat", label: "Chat" },
  { href: "/image", label: "Images" },
  { href: "/video", label: "Video" },
  { href: "/archive", label: "Archive" },
  { href: "/code", label: "Code" },
  { href: "/settings", label: "Settings" },
] as const;

export function HeaderNav() {
  const pathname = usePathname();

  return (
    <nav
      aria-label="Primary"
      className="app-horizontal-scroll flex min-w-0 items-center gap-1 overflow-x-auto border-l border-border pl-2 md:hidden"
    >
      {LINKS.map((l) => {
        const active = pathname === l.href || pathname.startsWith(`${l.href}/`);
        return (
          <Button
            key={l.href}
            asChild
            variant={active ? "secondary" : "ghost"}
            size="sm"
            className="shrink-0"
          >
            <Link href={l.href} aria-current={active ? "page" : undefined}>
              {l.label}
            </Link>
          </Button>
        );
      })}
    </nav>
  );
}
