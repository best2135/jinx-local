"use client";

import { useEffect, useState } from "react";

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

interface GpuInfo {
  index: number;
  name: string;
  utilization_pct: number;
  vram_used_mb: number;
  vram_total_mb: number;
  temp_c: number;
}

interface ContainerInfo {
  name: string;
  status: "healthy" | "down";
}

interface SystemHealth {
  gpu: GpuInfo[];
  containers: ContainerInfo[];
}

const POLL_INTERVAL_MS = 5000;

function gbLabel(usedMb: number, totalMb: number): string {
  return `${(usedMb / 1024).toFixed(1)}/${(totalMb / 1024).toFixed(1)}GB`;
}

interface SystemHealthWidgetProps {
  /** Rendered in place of this widget's usual `null` when there's no GPU/health data to show. */
  fallback?: React.ReactNode;
}

/**
 * Compact GPU/VRAM + container-health indicator in the shared header —
 * polls /api/system/health/web the way GenerationProvider.tsx's job-status
 * effects already do (setInterval + an immediate first call + a `stopped`
 * cleanup flag). Renders `fallback` (or nothing, by default) on a GPU-less
 * dev machine or if the backend can't be reached — this is ambient
 * telemetry, not a primary control, so it degrades silently rather than
 * showing an error banner.
 */
export function SystemHealthWidget({ fallback = null }: SystemHealthWidgetProps = {}) {
  const [health, setHealth] = useState<SystemHealth | null>(null);

  useEffect(() => {
    let stopped = false;

    async function poll() {
      try {
        const res = await fetch("/api/system/health/web");
        if (!res.ok) throw new Error("unreachable");
        const data = (await res.json()) as SystemHealth;
        if (!stopped) setHealth(data);
      } catch {
        if (!stopped) setHealth(null);
      }
    }

    const id = setInterval(() => void poll(), POLL_INTERVAL_MS);
    void poll();
    return () => {
      stopped = true;
      clearInterval(id);
    };
  }, []);

  if (!health) return fallback;

  const gpu = health.gpu[0];
  const down = health.containers.filter((c) => c.status === "down");
  if (!gpu && down.length === 0) return fallback;

  const breakdown = [
    ...health.gpu.map((g) => `${g.name}: ${g.utilization_pct}% · ${gbLabel(g.vram_used_mb, g.vram_total_mb)} · ${g.temp_c}°C`),
    ...health.containers.map((c) => `${c.name}: ${c.status}`),
  ];

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className="hidden items-center gap-2 text-xs text-muted-foreground sm:inline-flex">
          <span aria-hidden className={`size-1.5 rounded-full ${down.length ? "bg-destructive" : "bg-emerald-500"}`} />
          {down.length > 0
            ? `${down[0].name} down`
            : gpu
              ? `GPU ${gpu.utilization_pct}% · ${gbLabel(gpu.vram_used_mb, gpu.vram_total_mb)}`
              : null}
        </span>
      </TooltipTrigger>
      <TooltipContent side="bottom" className="whitespace-pre-line text-left">
        {breakdown.join("\n")}
      </TooltipContent>
    </Tooltip>
  );
}
