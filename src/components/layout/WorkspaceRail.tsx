"use client";

import { useEffect, useState, type ComponentType } from "react";
import {
  PanelLeftClose,
  PanelLeftOpen,
} from "lucide-react";

import { Logomark } from "../Logomark";
import { Button } from "../ui/button";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "../ui/tooltip";
import { cn } from "../../lib/utils";

export interface WorkspaceNavigationItem {
  id: string;
  label: string;
  Icon: ComponentType<{ className?: string }>;
}

export interface WorkspaceRailProps {
  items: readonly WorkspaceNavigationItem[];
  activeId: string;
  onNavigate: (id: string) => void;
  onHome?: () => void;
  homeLabel?: string;
  homeAriaLabel?: string;
  settingsId?: string;
  storageKey?: string;
  defaultExpanded?: boolean;
  chatSlotRef?: (element: HTMLDivElement | null) => void;
}

const DEFAULT_STORAGE_KEY = "jinx:rail-expanded";

function readStoredExpanded(storageKey: string): boolean | null {
  try {
    const raw = window.localStorage.getItem(storageKey);
    return raw === null ? null : raw === "1";
  } catch {
    return null;
  }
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
          className="grid size-11 shrink-0 place-items-center rounded-lg text-sidebar-foreground/70 transition-colors hover:bg-sidebar-accent hover:text-sidebar-accent-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <Icon className="size-4" />
        </button>
      </TooltipTrigger>
      {tooltipsEnabled && <TooltipContent side="right">{label}</TooltipContent>}
    </Tooltip>
  );
}

function HomeRailLink({
  expanded,
  homeLabel,
  homeAriaLabel,
  onHome,
  tooltipsEnabled,
}: {
  expanded: boolean;
  homeLabel: string;
  homeAriaLabel: string;
  onHome?: () => void;
  tooltipsEnabled: boolean;
}) {
  const className = cn(
    "flex min-h-11 items-center gap-3 rounded-lg text-sidebar-foreground transition-colors hover:bg-sidebar-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
    expanded ? "min-w-0 flex-1 px-3" : "w-11 justify-center",
  );

  const content = (
    <>
      <span className="grid size-6 shrink-0 place-items-center">
        <Logomark size={18} />
      </span>
      <span className={cn("truncate font-display text-base font-semibold tracking-[-0.02em]", expanded ? "inline" : "sr-only")}>
        {homeLabel}
      </span>
    </>
  );

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button type="button" onClick={onHome ?? (() => window.location.assign("/"))} aria-label={homeAriaLabel} className={className}>
          {content}
        </button>
      </TooltipTrigger>
      {!expanded && tooltipsEnabled && <TooltipContent side="right">Home</TooltipContent>}
    </Tooltip>
  );
}

function RailLink({
  item,
  active,
  expanded,
  tooltipsEnabled,
  onNavigate,
}: {
  item: WorkspaceNavigationItem;
  active: boolean;
  expanded: boolean;
  tooltipsEnabled: boolean;
  onNavigate: (id: string) => void;
}) {
  const { Icon } = item;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          onClick={() => onNavigate(item.id)}
          aria-label={item.label}
          aria-current={active ? "page" : undefined}
          data-active={active ? "true" : "false"}
          className={cn(
            "group flex min-h-11 items-center gap-3 rounded-lg text-left text-sidebar-foreground/70 transition-colors duration-150 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            expanded ? "w-full px-3" : "w-11 justify-center",
            active && "bg-sidebar-accent text-sidebar-accent-foreground",
          )}
        >
          <Icon className={cn("size-[19px] shrink-0", active && "stroke-[2.25]")} />
          <span className={cn("truncate text-sm font-medium", expanded ? "inline" : "sr-only")}>{item.label}</span>
        </button>
      </TooltipTrigger>
      {!expanded && tooltipsEnabled && <TooltipContent side="right">{item.label}</TooltipContent>}
    </Tooltip>
  );
}

/**
 * Callback-driven version of the web AppRail. It deliberately knows nothing
 * about Next navigation, so the same geometry can host the Tauri workspace.
 */
export function WorkspaceRail({
  items,
  activeId,
  onNavigate,
  onHome,
  homeLabel = "jinx ai",
  homeAriaLabel = "Jinx AI home",
  settingsId,
  storageKey = DEFAULT_STORAGE_KEY,
  defaultExpanded = activeId === "chat",
  chatSlotRef,
}: WorkspaceRailProps) {
  const [expandedOverride, setExpandedOverride] = useState<boolean | null>(null);
  const [tooltipsEnabled, setTooltipsEnabled] = useState(false);

  useEffect(() => {
    function syncFromStorage() {
      setExpandedOverride(readStoredExpanded(storageKey));
    }
    syncFromStorage();
  }, [storageKey]);

  const expanded = expandedOverride ?? defaultExpanded;

  useEffect(() => {
    const timeout = window.setTimeout(() => setTooltipsEnabled(true), 220);
    return () => window.clearTimeout(timeout);
  }, [expanded]);

  function toggleExpanded() {
    const next = !expanded;
    setTooltipsEnabled(false);
    setExpandedOverride(next);
    try {
      window.localStorage.setItem(storageKey, next ? "1" : "0");
    } catch {
      // The preference remains active for this session when storage is unavailable.
    }
  }

  const settingsItem = settingsId ? items.find((item) => item.id === settingsId) : undefined;
  const primaryItems = settingsItem ? items.filter((item) => item.id !== settingsId) : items;

  return (
    <TooltipProvider delayDuration={0}>
      <aside
        className={cn(
          "hidden shrink-0 flex-col overflow-hidden border-r border-sidebar-border bg-sidebar transition-[width] duration-200 ease-out md:flex",
          expanded ? "w-[19rem]" : "w-[4.25rem]",
        )}
        aria-label="Workspace navigation"
      >
        <div className="flex shrink-0 items-center gap-1 px-2 pt-2">
          <HomeRailLink
            expanded={expanded}
            homeLabel={homeLabel}
            homeAriaLabel={homeAriaLabel}
            onHome={onHome}
            tooltipsEnabled={tooltipsEnabled}
          />
          {expanded && <RailToggle expanded={expanded} onClick={toggleExpanded} tooltipsEnabled={tooltipsEnabled} />}
        </div>
        {!expanded && (
          <div className="flex shrink-0 justify-center px-2 pt-1">
            <RailToggle expanded={expanded} onClick={toggleExpanded} tooltipsEnabled={tooltipsEnabled} />
          </div>
        )}

        <nav className={cn("flex shrink-0 flex-col gap-1 px-2 py-3", expanded ? "items-stretch" : "items-center")} aria-label="Primary">
          {primaryItems.map((item) => (
            <RailLink key={item.id} item={item} active={activeId === item.id} expanded={expanded} tooltipsEnabled={tooltipsEnabled} onNavigate={onNavigate} />
          ))}
        </nav>

        <div className="flex min-h-0 flex-1 flex-col">
          {expanded && activeId === "chat" && chatSlotRef ? (
            <div ref={chatSlotRef} className="flex min-h-0 flex-1 flex-col border-t border-sidebar-border" />
          ) : null}
        </div>

        {settingsItem ? (
          <div className={cn("flex shrink-0 flex-col px-2 py-3", expanded ? "items-stretch" : "items-center")}>
            <RailLink item={settingsItem} active={activeId === settingsItem.id} expanded={expanded} tooltipsEnabled={tooltipsEnabled} onNavigate={onNavigate} />
          </div>
        ) : null}
      </aside>
    </TooltipProvider>
  );
}

export function WorkspaceMobileNavigation({
  items,
  activeId,
  onNavigate,
}: {
  items: readonly WorkspaceNavigationItem[];
  activeId: string;
  onNavigate: (id: string) => void;
}) {
  return (
    <nav aria-label="Primary" className="app-horizontal-scroll flex min-w-0 items-center gap-1 overflow-x-auto border-l border-border pl-2 md:hidden">
      {items.map((item) => (
        <Button
          key={item.id}
          type="button"
          variant={activeId === item.id ? "secondary" : "ghost"}
          size="sm"
          onClick={() => onNavigate(item.id)}
          aria-current={activeId === item.id ? "page" : undefined}
          className="shrink-0"
        >
          {item.label}
        </Button>
      ))}
    </nav>
  );
}

export function WorkspaceMobileBrand({ onClick, label = "jinx ai" }: { onClick: () => void; label?: string }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label="Jinx AI home"
      className="group -ml-2 flex min-h-11 shrink-0 items-center gap-2 rounded-lg px-2 text-foreground underline-offset-4 hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring md:hidden"
    >
      <span className="grid size-8 shrink-0 place-items-center">
        <Logomark size={16} />
      </span>
      <span className="whitespace-nowrap font-display text-[16px] font-semibold tracking-[-0.02em] group-hover:underline">{label}</span>
    </button>
  );
}
