"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, ViewTransition } from "react";
import { Archive, Image as ImageIcon, MessageSquare, PanelLeftClose, PanelLeftOpen, Settings, Video } from "lucide-react";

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

const RAIL_EXPANDED_STORAGE_KEY = "jinx:rail-expanded";

function readStoredExpanded(): boolean | null {
  try {
    const raw = window.localStorage.getItem(RAIL_EXPANDED_STORAGE_KEY);
    return raw === null ? null : raw === "1";
  } catch {
    return null;
  }
}

function isActivePath(pathname: string, href: string) {
  return pathname === href || pathname.startsWith(`${href}/`);
}

function RailLink({
  href,
  label,
  Icon,
  active,
  expanded,
}: {
  href: string;
  label: string;
  Icon: React.ComponentType<{ className?: string }>;
  active: boolean;
  expanded: boolean;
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
            "group flex items-center gap-3 rounded-lg text-sidebar-foreground/70 transition-colors hover:bg-sidebar-accent hover:text-sidebar-accent-foreground active:translate-y-px",
            expanded ? "h-10 w-full px-3" : "h-10 w-10 justify-center",
            active && "bg-sidebar-accent text-sidebar-accent-foreground",
          )}
        >
          <Icon className={cn("size-[19px] shrink-0", active && "stroke-[2.25]")} />
          <span className={cn("truncate text-sm font-medium", expanded ? "inline" : "sr-only")}>{label}</span>
        </Link>
      </TooltipTrigger>
      {!expanded && <TooltipContent side="right">{label}</TooltipContent>}
    </Tooltip>
  );
}

export function AppRail() {
  const pathname = usePathname();
  const settingsActive = isActivePath(pathname, "/settings");
  const isChatRoute = isActivePath(pathname, "/chat");
  const { setSlot } = useChatRailSlot();
  const [expandedOverride, setExpandedOverride] = useState<boolean | null>(null);

  // Reads localStorage only after mount, matching ThemeToggle's pattern —
  // avoids an SSR/hydration mismatch, since the stored value can't be known
  // on the server.
  useEffect(() => {
    function syncFromStorage() {
      setExpandedOverride(readStoredExpanded());
    }
    syncFromStorage();
  }, []);

  // No stored preference yet: fall back to the original route-based default
  // (open on /chat, collapsed elsewhere). Once the user toggles it once,
  // that explicit choice wins on every route until they toggle it again.
  const expanded = expandedOverride ?? isChatRoute;

  function toggleExpanded() {
    const next = !expanded;
    setExpandedOverride(next);
    try {
      window.localStorage.setItem(RAIL_EXPANDED_STORAGE_KEY, next ? "1" : "0");
    } catch {
      // Toggle still works this session even if storage is blocked/unavailable.
    }
  }

  return (
    <aside
      className={cn(
        "hidden shrink-0 flex-col overflow-hidden border-r border-sidebar-border bg-sidebar transition-[width] duration-200 ease-out md:flex",
        expanded ? "w-[19rem]" : "w-[4.25rem]",
      )}
      aria-label="Workspace navigation"
    >
      <div
        className={cn(
          "flex h-14 shrink-0 items-center border-b border-sidebar-border",
          expanded ? "justify-start px-3" : "justify-center",
        )}
      >
        <Link
          href="/"
          aria-label="Jinx AI home"
          className={cn(
            "flex min-h-10 items-center rounded-lg text-sidebar-foreground transition-colors hover:bg-sidebar-accent",
            expanded ? "gap-2 px-2" : "h-9 w-9 justify-center",
          )}
        >
          <span className="grid size-8 shrink-0 place-items-center">
            <Logomark size={expanded ? 16 : 19} />
          </span>
          {expanded && <span className="font-display text-[16px] font-semibold tracking-[-0.02em]">jinx ai</span>}
        </Link>
      </div>

      <button
        type="button"
        onClick={toggleExpanded}
        aria-label={expanded ? "Collapse navigation" : "Expand navigation"}
        aria-expanded={expanded}
        className={cn(
          "flex shrink-0 items-center gap-2 border-b border-sidebar-border px-3 py-2 text-xs font-medium text-sidebar-foreground/70 transition-colors hover:bg-sidebar-accent hover:text-sidebar-accent-foreground",
          expanded ? "justify-between" : "justify-center",
        )}
      >
        {expanded && <span>Collapse</span>}
        {expanded ? <PanelLeftClose className="size-4" /> : <PanelLeftOpen className="size-4" />}
      </button>

      <ViewTransition default="none" enter="fade-in" exit="fade-out">
        {expanded && isChatRoute ? (
          // The horizontal icon strip is sized for the widened (19rem) rail
          // only — never render it collapsed, or four 40px icons overflow a
          // 4.25rem rail. Collapsed-on-/chat instead falls through to the
          // same vertical icon-only nav every other route uses below.
          <div key="chat" className="flex min-h-0 flex-1 flex-col">
            <nav
              className="flex shrink-0 items-center justify-start gap-1.5 border-b border-sidebar-border px-2 py-2.5"
              aria-label="Primary"
            >
              {NAV_ITEMS.map(({ href, label, Icon }) => (
                <RailLink
                  key={href}
                  href={href}
                  label={label}
                  Icon={Icon}
                  active={isActivePath(pathname, href)}
                  expanded={false}
                />
              ))}
            </nav>
            {/* ChatClient portals its session list (new/search/history) in here on desktop. */}
            <div ref={(element) => setSlot(element)} className="flex min-h-0 flex-1 flex-col" />
          </div>
        ) : (
          <nav
            key="icons"
            className={cn("flex flex-1 flex-col gap-1.5 px-2 py-4", expanded ? "items-stretch" : "items-center")}
            aria-label="Primary"
          >
            {NAV_ITEMS.map(({ href, label, Icon }) => (
              <RailLink
                key={href}
                href={href}
                label={label}
                Icon={Icon}
                active={isActivePath(pathname, href)}
                expanded={expanded}
              />
            ))}
          </nav>
        )}
      </ViewTransition>

      <div
        className={cn(
          "flex shrink-0 flex-col border-t border-sidebar-border px-2 py-3",
          expanded ? "items-stretch" : "items-center",
        )}
      >
        <RailLink href="/settings" label="Settings" Icon={Settings} active={settingsActive} expanded={expanded} />
      </div>
    </aside>
  );
}
