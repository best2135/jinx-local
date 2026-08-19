import { SystemHealthWidget } from "@/components/SystemHealthWidget";

/**
 * The one compact "this is local" indicator in the shared header — replaces
 * what used to be three separate labels (AppRail's footer text, and two
 * hardcoded pills in Header) asserting the same fact in different words.
 * Shows live GPU/VRAM stats when available (SystemHealthWidget's existing
 * silent-degrade poll), otherwise a plain "local" fallback in the same slot.
 */
export function SystemStatus() {
  return (
    <SystemHealthWidget
      fallback={
        <span className="hidden items-center gap-2 text-xs text-muted-foreground sm:inline-flex">
          <span aria-hidden className="size-1.5 rounded-full bg-emerald-500" />
          local
        </span>
      }
    />
  );
}
