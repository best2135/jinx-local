"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";

import { Logomark } from "@/components/Logomark";

type IconProps = { size?: number };

function ChatIcon({ size = 19 }: IconProps) {
  return (
    <svg aria-hidden width={size} height={size} viewBox="0 0 24 24" fill="none">
      <path
        d="M4.5 5.75a2.25 2.25 0 0 1 2.25-2.25h10.5a2.25 2.25 0 0 1 2.25 2.25v7.5a2.25 2.25 0 0 1-2.25 2.25H10l-4.25 3.75V15.5A2.25 2.25 0 0 1 4.5 13.25z"
        stroke="currentColor"
        strokeWidth="1.55"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function ImageIcon({ size = 19 }: IconProps) {
  return (
    <svg aria-hidden width={size} height={size} viewBox="0 0 24 24" fill="none">
      <rect x="3.5" y="4.5" width="17" height="15" rx="3" stroke="currentColor" strokeWidth="1.55" />
      <circle cx="9" cy="10" r="1.5" stroke="currentColor" strokeWidth="1.55" />
      <path
        d="m5 17 4.4-4.4a2 2 0 0 1 2.65-.1L14 14.2l2-2a2 2 0 0 1 2.7.1l1.8 1.8"
        stroke="currentColor"
        strokeWidth="1.55"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function VideoIcon({ size = 19 }: IconProps) {
  return (
    <svg aria-hidden width={size} height={size} viewBox="0 0 24 24" fill="none">
      <rect x="3.5" y="5.5" width="12.5" height="13" rx="3" stroke="currentColor" strokeWidth="1.55" />
      <path
        d="m18 9.5 2.4-1.4a.9.9 0 0 1 1.35.78v5.24a.9.9 0 0 1-1.35.78L18 13.5"
        stroke="currentColor"
        strokeWidth="1.55"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function ArchiveIcon({ size = 19 }: IconProps) {
  return (
    <svg aria-hidden width={size} height={size} viewBox="0 0 24 24" fill="none">
      <path d="M4.5 7.5h15v11h-15z" stroke="currentColor" strokeWidth="1.55" strokeLinejoin="round" />
      <path d="M3.5 4.5h17v3h-17zM9 11.5h6" stroke="currentColor" strokeWidth="1.55" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function SettingsIcon({ size = 19 }: IconProps) {
  return (
    <svg aria-hidden width={size} height={size} viewBox="0 0 24 24" fill="none">
      <path
        d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0L6.2 6.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.38a2 2 0 0 0-.73-2.73l-.15-.09a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2Z"
        stroke="currentColor"
        strokeWidth="1.25"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx="12" cy="12" r="3" stroke="currentColor" strokeWidth="1.25" />
    </svg>
  );
}

function SidebarIcon({ size = 18 }: IconProps) {
  return (
    <svg aria-hidden width={size} height={size} viewBox="0 0 24 24" fill="none">
      <path d="M4 6.5h16M4 12h16M4 17.5h16" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
    </svg>
  );
}

const NAV_ITEMS = [
  { href: "/chat", label: "Chat", Icon: ChatIcon },
  { href: "/image", label: "Images", Icon: ImageIcon },
  { href: "/video", label: "Video", Icon: VideoIcon },
  { href: "/archive", label: "Archive", Icon: ArchiveIcon },
] as const;

function isActivePath(pathname: string, href: string) {
  return pathname === href || pathname.startsWith(`${href}/`);
}

export function AppRail() {
  const pathname = usePathname();
  const [expanded, setExpanded] = useState(false);

  return (
    <aside
      className={`app-rail hidden shrink-0 flex-col border-r border-rule md:flex ${expanded ? "app-rail--expanded w-64" : "w-[4.25rem]"}`}
      aria-label="Workspace navigation"
    >
      <div className={`flex h-14 items-center border-b border-rule ${expanded ? "justify-between px-3" : "justify-center"}`}>
        <Link
          href="/"
          aria-label="Jinx AI home"
          className={`app-rail__brand flex min-h-10 items-center gap-2 rounded-xl px-2 text-ink transition-colors hover:bg-paper-3 ${expanded ? "w-full" : "justify-center"}`}
        >
          <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-paper text-ink">
            <Logomark size={18} />
          </span>
          {expanded && <span className="truncate font-display text-sm font-medium">jinx ai</span>}
        </Link>
        {expanded && (
          <button
            type="button"
            aria-label="Collapse sidebar"
            title="Collapse sidebar"
            onClick={() => setExpanded(false)}
            className="app-rail__toggle grid h-9 w-9 shrink-0 place-items-center rounded-lg text-ink-2 hover:bg-paper-3 hover:text-ink"
          >
            <SidebarIcon />
          </button>
        )}
      </div>

      {!expanded && (
        <button
          type="button"
          aria-label="Expand sidebar"
          title="Expand sidebar"
          onClick={() => setExpanded(true)}
          className="app-rail__toggle mx-auto mt-3 grid h-9 w-9 shrink-0 place-items-center rounded-lg text-ink-2 hover:bg-paper hover:text-ink"
        >
          <SidebarIcon />
        </button>
      )}

      <nav className={`flex flex-1 flex-col gap-1.5 py-3 ${expanded ? "px-2" : "items-center px-2"}`} aria-label="Primary">
        {expanded && (
          <Link href="/chat" className="app-rail__action mb-1 flex min-h-10 items-center gap-2 rounded-xl px-2.5 text-[13px] text-ink-2 hover:bg-paper hover:text-ink">
            <span className="grid h-5 w-5 place-items-center text-ink"><ChatIcon size={17} /></span>
            <span>New chat</span>
          </Link>
        )}
        {NAV_ITEMS.map(({ href, label, Icon }) => {
          const active = isActivePath(pathname, href);
          return (
            <Link
              key={href}
              href={href}
              title={label}
              aria-label={label}
              aria-current={active ? "page" : undefined}
              data-active={active ? "true" : "false"}
              className={`app-rail__link group relative flex min-h-10 items-center rounded-xl text-ink-2 transition-[background-color,color,transform] hover:bg-paper hover:text-ink active:translate-y-px ${expanded ? "w-full gap-2.5 px-2.5" : "w-10 justify-center"}`}
            >
              {active && <span aria-hidden className="absolute -left-2 h-5 w-0.5 rounded-r-full bg-ink" />}
              <Icon />
              <span className={expanded ? "truncate text-[13px]" : "sr-only"}>{label}</span>
            </Link>
          );
        })}
      </nav>

      <div className={`flex flex-col gap-1.5 border-t border-rule px-2 py-3 ${expanded ? "" : "items-center"}`}>
        <Link
          href="/settings"
          title="Settings"
          aria-label="Settings"
          aria-current={isActivePath(pathname, "/settings") ? "page" : undefined}
          data-active={isActivePath(pathname, "/settings") ? "true" : "false"}
          className={`app-rail__link group relative flex min-h-10 items-center rounded-xl text-ink-2 transition-[background-color,color,transform] hover:bg-paper hover:text-ink active:translate-y-px ${expanded ? "w-full gap-2.5 px-2.5" : "w-10 justify-center"}`}
        >
          {isActivePath(pathname, "/settings") && <span aria-hidden className="absolute -left-2 h-5 w-0.5 rounded-r-full bg-ink" />}
          <SettingsIcon />
          <span className={expanded ? "truncate text-[13px]" : "sr-only"}>Settings</span>
        </Link>
        <span className={`${expanded ? "px-2.5" : ""} mt-1 font-mono text-[9px] uppercase tracking-[0.14em] text-ink-2`}>local</span>
      </div>
    </aside>
  );
}
