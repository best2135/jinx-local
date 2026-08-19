"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ViewTransition } from "react";
import { Archive, Image as ImageIcon, MessageSquare, Settings, Video } from "lucide-react";

import { useChatRailSlot } from "@/components/ChatRailSlot";
import { Logomark } from "@/components/Logomark";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

const NAV_ITEMS = [
  { href: "/chat", label: "Chat", Icon: MessageSquare },
  { href: "/image", label: "Images", Icon: ImageIcon },
  { href: "/video", label: "Video", Icon: Video },
  { href: "/archive", label: "Archive", Icon: Archive },
] as const;

function isActivePath(pathname: string, href: string) {
  return pathname === href || pathname.startsWith(`${href}/`);
}

function RailLink({
  href,
  label,
  Icon,
  active,
}: {
  href: string;
  label: string;
  Icon: React.ComponentType<{ className?: string }>;
  active: boolean;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Link
          href={href}
          aria-label={label}
          aria-current={active ? "page" : undefined}
          data-active={active ? "true" : "false"}
          className={cn(
            "group relative grid h-10 w-10 place-items-center rounded-lg text-sidebar-foreground/70 transition-colors hover:bg-sidebar-accent hover:text-sidebar-accent-foreground active:translate-y-px",
            active && "bg-sidebar-accent text-sidebar-accent-foreground",
          )}
        >
          {active && (
            <span
              aria-hidden
              className="absolute -left-2 h-5 w-0.5 rounded-r-full bg-sidebar-primary"
            />
          )}
          <Icon className="size-[19px]" />
          <span className="sr-only">{label}</span>
        </Link>
      </TooltipTrigger>
      <TooltipContent side="right">{label}</TooltipContent>
    </Tooltip>
  );
}

export function AppRail() {
  const pathname = usePathname();
  const settingsActive = isActivePath(pathname, "/settings");
  const isChatRoute = isActivePath(pathname, "/chat");
  const { setSlot } = useChatRailSlot();

  return (
    <aside
      className={cn(
        "hidden shrink-0 flex-col overflow-hidden border-r border-sidebar-border bg-sidebar transition-[width] duration-200 ease-out md:flex",
        isChatRoute ? "w-[19rem]" : "w-[4.25rem]",
      )}
      aria-label="Workspace navigation"
    >
      <div className="flex h-14 shrink-0 items-center justify-center border-b border-sidebar-border">
        <Link
          href="/"
          aria-label="Jinx AI home"
          className="grid h-9 w-9 place-items-center rounded-lg text-sidebar-foreground transition-colors hover:bg-sidebar-accent"
        >
          <Logomark size={19} />
        </Link>
      </div>

      <ViewTransition default="none" enter="fade-in" exit="fade-out">
        {isChatRoute ? (
          <div key="chat" className="flex min-h-0 flex-1 flex-col">
            <nav
              className="flex shrink-0 items-center justify-center gap-1.5 border-b border-sidebar-border px-2 py-2.5"
              aria-label="Primary"
            >
              {NAV_ITEMS.map(({ href, label, Icon }) => (
                <RailLink key={href} href={href} label={label} Icon={Icon} active={isActivePath(pathname, href)} />
              ))}
            </nav>
            {/* ChatClient portals its session list (new/search/history) in here on desktop. */}
            <div ref={(element) => setSlot(element)} className="flex min-h-0 flex-1 flex-col" />
          </div>
        ) : (
          <nav key="icons" className="flex flex-1 flex-col items-center gap-1.5 px-2 py-4" aria-label="Primary">
            {NAV_ITEMS.map(({ href, label, Icon }) => (
              <RailLink key={href} href={href} label={label} Icon={Icon} active={isActivePath(pathname, href)} />
            ))}
          </nav>
        )}
      </ViewTransition>

      <div className="flex shrink-0 flex-col items-center gap-1.5 border-t border-sidebar-border px-2 py-3">
        <RailLink href="/settings" label="Settings" Icon={Settings} active={settingsActive} />
        <span className="mt-1 font-mono text-[9px] uppercase tracking-[0.14em] text-sidebar-foreground/60">
          local
        </span>
      </div>
    </aside>
  );
}
