"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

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

  return (
    <aside className="app-rail hidden w-[216px] shrink-0 flex-col border-r border-border-default xl:flex" aria-label="Workspace navigation">
      <div className="flex h-14 items-center border-b border-border-default px-3">
        <Link
          href="/"
          aria-label="Jinx AI home"
          className="app-rail__brand flex min-h-10 w-full items-center gap-2.5 rounded-md px-2 text-text-primary"
        >
          <span className="app-rail__mark grid size-7 place-items-center rounded-md">
            <Logomark size={15} />
          </span>
          <span className="text-[14px] font-semibold tracking-[-0.02em]">jinx</span>
          <span className="ml-auto font-mono text-[9px] tracking-[0.08em] text-text-tertiary">LOCAL</span>
        </Link>
      </div>

      <nav className="flex flex-1 flex-col gap-0.5 px-2 py-3" aria-label="Primary">
        <p className="app-rail__label px-2 pb-1 pt-1">Workspace</p>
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
              className="app-rail__link group relative flex min-h-9 w-full items-center gap-2.5 px-2 text-text-secondary"
            >
              <Icon />
              <span className="truncate text-[13px] font-medium">{label}</span>
            </Link>
          );
        })}
      </nav>

      <div className="flex flex-col border-t border-border-default px-2 py-2">
        <Link
          href="/settings"
          title="Settings"
          aria-label="Settings"
          aria-current={isActivePath(pathname, "/settings") ? "page" : undefined}
          data-active={isActivePath(pathname, "/settings") ? "true" : "false"}
          className="app-rail__link group relative flex min-h-9 w-full items-center gap-2.5 px-2 text-text-secondary"
        >
          <SettingsIcon />
          <span className="truncate text-[13px] font-medium">Settings</span>
        </Link>
      </div>
    </aside>
  );
}
