"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";

const LINKS = [
  { href: "/chat", label: "Chat" },
  { href: "/image", label: "Images" },
  { href: "/video", label: "Video" },
  { href: "/archive", label: "Archive" },
  { href: "/settings", label: "Settings" },
] as const;

function isActivePath(pathname: string, href: string) {
  return pathname === href || pathname.startsWith(`${href}/`);
}

function ChevronDown({ open }: { open: boolean }) {
  return (
    <svg aria-hidden width="15" height="15" viewBox="0 0 24 24" fill="none" className={open ? "rotate-180" : ""}>
      <path d="m7 9 5 5 5-5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function HeaderNav() {
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const active = LINKS.find((link) => isActivePath(pathname, link.href)) ?? LINKS[0];

  useEffect(() => {
    if (!open) return;

    const closeOnPointer = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      requestAnimationFrame(() => triggerRef.current?.focus());
    };

    document.addEventListener("pointerdown", closeOnPointer);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOnPointer);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [open]);

  return (
    <div ref={rootRef} className="app-mobile-route-nav md:hidden">
      <button
        ref={triggerRef}
        type="button"
        aria-expanded={open}
        aria-controls="mobile-route-menu"
        onClick={() => setOpen((current) => !current)}
        className="app-mobile-route-nav__trigger flex min-h-10 items-center gap-2 rounded-xl border border-transparent px-2.5 text-xs font-medium text-ink-2 hover:border-rule hover:bg-paper-2 hover:text-ink"
      >
        <span>{active.label}</span>
        <ChevronDown open={open} />
      </button>

      {open && (
        <nav id="mobile-route-menu" aria-label="Primary" className="app-mobile-route-nav__menu">
          {LINKS.map((link) => {
            const linkActive = isActivePath(pathname, link.href);
            return (
              <Link
                key={link.href}
                href={link.href}
                aria-current={linkActive ? "page" : undefined}
                data-active={linkActive ? "true" : "false"}
                onClick={() => setOpen(false)}
                className="app-mobile-route-nav__item"
              >
                <span>{link.label}</span>
              </Link>
            );
          })}
        </nav>
      )}
    </div>
  );
}
