"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import {
  Activity,
  Archive,
  Code2,
  DatabaseBackup,
  Image as ImageIcon,
  MessageSquare,
  PanelLeftClose,
  PanelLeftOpen,
  Settings,
  Video,
} from "lucide-react";

import { useChatRailSlot } from "@/components/ChatRailSlot";
import { Logomark } from "@/components/Logomark";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

const NAV_ITEMS = [
  { href: "/chat", label: "Chat", Icon: MessageSquare },
  { href: "/image", label: "Images", Icon: ImageIcon },
  { href: "/video", label: "Video", Icon: Video },
  { href: "/archive", label: "Archive", Icon: Archive },
  { href: "/code", label: "Code", Icon: Code2 },
  { href: "/diagnostics", label: "Diagnostics", Icon: Activity },
  { href: "/backup", label: "Backup", Icon: DatabaseBackup },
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
  if (href === "/") return pathname === "/";
  return pathname === href || pathname.startsWith(`${href}/`);
}

function RailLink({
  href,
  label,
  Icon,
  active,
  expanded,
  tooltipsEnabled,
}: {
  href: string;
  label: string;
  Icon: React.ComponentType<{ className?: string }>;
  active: boolean;
  expanded: boolean;
  tooltipsEnabled: boolean;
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
            "group flex min-h-11 items-center gap-3 rounded-lg text-sidebar-foreground/70 transition-colors duration-150 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground",
            expanded ? "w-full px-3" : "w-11 justify-center",
            active && "bg-sidebar-accent text-sidebar-accent-foreground",
          )}
        >
          <Icon className={cn("size-[19px] shrink-0", active && "stroke-[2.25]")} />
          <span className={cn("truncate text-sm font-medium", expanded ? "inline" : "sr-only")}>{label}</span>
        </Link>
      </TooltipTrigger>
      {!expanded && tooltipsEnabled && <TooltipContent side="right">{label}</TooltipContent>}
    </Tooltip>
  );
}

function HomeRailLink({ expanded, tooltipsEnabled }: { expanded: boolean; tooltipsEnabled: boolean }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Link
          href="/"
          aria-label="Jinx AI home"
          className={cn(
            "flex min-h-11 items-center gap-3 rounded-lg text-sidebar-foreground transition-colors duration-150 hover:bg-sidebar-accent",
            expanded ? "min-w-0 flex-1 px-3" : "w-11 justify-center",
          )}
        >
          <span className="grid size-6 shrink-0 place-items-center">
            <Logomark size={18} />
          </span>
          <span className={cn("truncate font-display text-base font-semibold tracking-[-0.02em]", expanded ? "inline" : "sr-only")}>
            jinx ai
          </span>
        </Link>
      </TooltipTrigger>
      {!expanded && tooltipsEnabled && <TooltipContent side="right">Home</TooltipContent>}
    </Tooltip>
  );
}

function RailToggle({ expanded, onClick, tooltipsEnabled }: { expanded: boolean; onClick: () => void; tooltipsEnabled: boolean }) {
  const Icon = expanded ? PanelLeftClose : PanelLeftOpen;
  const label = expanded ? "Collapse navigation" : "Expand navigation";

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          onClick={onClick}
          aria-label={label}
          aria-expanded={expanded}
          className="grid size-11 shrink-0 place-items-center rounded-lg text-sidebar-foreground/70 transition-colors hover:bg-sidebar-accent hover:text-sidebar-accent-foreground"
        >
          <Icon className="size-4" />
        </button>
      </TooltipTrigger>
      {tooltipsEnabled && <TooltipContent side="right">{label}</TooltipContent>}
    </Tooltip>
  );
}

export function AppRail() {
  const pathname = usePathname();
  const settingsActive = isActivePath(pathname, "/settings");
  const isChatRoute = isActivePath(pathname, "/chat");
  const { setSlot } = useChatRailSlot();
  const [expandedOverride, setExpandedOverride] = useState<boolean | null>(null);
  const [tooltipsEnabled, setTooltipsEnabled] = useState(false);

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

  useEffect(() => {
    const timeout = window.setTimeout(() => setTooltipsEnabled(true), 220);
    return () => window.clearTimeout(timeout);
  }, [expanded]);

  function toggleExpanded() {
    const next = !expanded;
    setTooltipsEnabled(false);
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
      <div className="flex shrink-0 items-center gap-1 px-2 pt-2">
        <HomeRailLink expanded={expanded} tooltipsEnabled={tooltipsEnabled} />
        {expanded && <RailToggle expanded={expanded} onClick={toggleExpanded} tooltipsEnabled={tooltipsEnabled} />}
      </div>
      {!expanded && (
        <div className="flex shrink-0 justify-center px-2 pt-1">
          <RailToggle expanded={expanded} onClick={toggleExpanded} tooltipsEnabled={tooltipsEnabled} />
        </div>
      )}

      <nav
        className={cn("flex shrink-0 flex-col gap-1 px-2 py-3", expanded ? "items-stretch" : "items-center")}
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
            tooltipsEnabled={tooltipsEnabled}
          />
        ))}
      </nav>

      <div className="flex min-h-0 flex-1 flex-col">
        {expanded && isChatRoute && (
          <div
            ref={(element) => setSlot(element)}
            className="flex min-h-0 flex-1 flex-col border-t border-sidebar-border"
          />
        )}
      </div>

      <div
        className={cn(
          "flex shrink-0 flex-col px-2 py-3",
          expanded ? "items-stretch" : "items-center",
        )}
      >
        <RailLink
          href="/settings"
          label="Settings"
          Icon={Settings}
          active={settingsActive}
          expanded={expanded}
          tooltipsEnabled={tooltipsEnabled}
        />
      </div>
    </aside>
  );
}
