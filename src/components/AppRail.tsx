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
        d="M12 8.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7Z"
        stroke="currentColor"
        strokeWidth="1.55"
      />
      <path
        d="m19.1 13.2 1.2.93-1.7 2.94-1.45-.55a7.4 7.4 0 0 1-1.33.77L15.6 18.8h-3.4l-.23-1.51a7.4 7.4 0 0 1-1.33-.77l-1.45.55-1.7-2.94 1.2-.93a7.3 7.3 0 0 1 0-1.54l-1.2-.93 1.7-2.94 1.45.55a7.4 7.4 0 0 1 1.33-.77L12.2 6.1h3.4l.23 1.47c.48.2.93.45 1.33.77l1.45-.55 1.7 2.94-1.2.93a7.3 7.3 0 0 1 0 1.54Z"
        stroke="currentColor"
        strokeWidth="1.25"
        strokeLinejoin="round"
      />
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
    <aside className="app-rail hidden w-[4.25rem] shrink-0 flex-col border-r border-rule bg-paper-2/55 md:flex" aria-label="Workspace navigation">
      <div className="flex h-14 items-center justify-center border-b border-rule">
        <Link
          href="/"
          aria-label="Jinx AI home"
          className="grid h-9 w-9 place-items-center rounded-xl bg-paper text-ink transition-colors hover:bg-paper-3"
        >
          <Logomark size={19} />
        </Link>
      </div>

      <nav className="flex flex-1 flex-col items-center gap-1.5 px-2 py-4" aria-label="Primary">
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
              className="app-rail__link group relative grid h-10 w-10 place-items-center rounded-xl text-ink-2 transition-[background-color,color,transform] hover:bg-paper hover:text-ink active:translate-y-px"
            >
              {active && <span aria-hidden className="absolute -left-2 h-5 w-0.5 rounded-r-full bg-ink" />}
              <Icon />
              <span className="sr-only">{label}</span>
            </Link>
          );
        })}
      </nav>

      <div className="flex flex-col items-center gap-1.5 border-t border-rule px-2 py-3">
        <Link
          href="/settings"
          title="Settings"
          aria-label="Settings"
          aria-current={isActivePath(pathname, "/settings") ? "page" : undefined}
          data-active={isActivePath(pathname, "/settings") ? "true" : "false"}
          className="app-rail__link group relative grid h-10 w-10 place-items-center rounded-xl text-ink-2 transition-[background-color,color,transform] hover:bg-paper hover:text-ink active:translate-y-px"
        >
          {isActivePath(pathname, "/settings") && <span aria-hidden className="absolute -left-2 h-5 w-0.5 rounded-r-full bg-ink" />}
          <SettingsIcon />
          <span className="sr-only">Settings</span>
        </Link>
        <span className="mt-1 font-mono text-[9px] uppercase tracking-[0.14em] text-ink-2">local</span>
      </div>
    </aside>
  );
}
