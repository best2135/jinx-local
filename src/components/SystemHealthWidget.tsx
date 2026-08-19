"use client";

import { useEffect, useState } from "react";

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

interface DiskInfo {
  mount: string;
  device: string;
  sources: string[];
  total_gb: number;
  used_gb: number;
  used_pct: number;
  read_kb_s: number;
  write_kb_s: number;
  reads_per_sec: number;
  writes_per_sec: number;
  util_pct: number;
}

interface SystemHealth {
  gpu: GpuInfo[];
  containers: ContainerInfo[];
  disk: DiskInfo[];
}

const POLL_INTERVAL_MS = 5000;

function gbLabel(usedMb: number, totalMb: number): string {
  return `${(usedMb / 1024).toFixed(1)}/${(totalMb / 1024).toFixed(1)}GB`;
}

/**
 * Compact GPU/VRAM + container-health indicator in the shared header —
 * polls /api/system/health/web the way GenerationProvider.tsx's job-status
 * effects already do (setInterval + an immediate first call + a `stopped`
 * cleanup flag). Renders nothing on a GPU-less dev machine or if the
 * backend can't be reached — this is ambient telemetry, not a primary
 * control, so it degrades silently rather than showing an error banner.
 */
export function SystemHealthWidget() {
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

  if (!health) return null;

  const gpu = health.gpu[0];
  const down = health.containers.filter((c) => c.status === "down");
  if (!gpu && down.length === 0) return null;

  const title = [
    ...health.gpu.map((g) => `${g.name}: ${g.utilization_pct}% · ${gbLabel(g.vram_used_mb, g.vram_total_mb)} · ${g.temp_c}°C`),
    ...health.containers.map((c) => `${c.name}: ${c.status}`),
    ...health.disk.map(
      (d) =>
        `disk ${d.mount} (${d.sources.join("/")}, ${d.device}): ${d.used_gb.toFixed(0)}/${d.total_gb.toFixed(0)}GB ` +
        `(${d.used_pct}%) · ${d.util_pct.toFixed(0)}% busy · r ${d.read_kb_s.toFixed(0)}KB/s · w ${d.write_kb_s.toFixed(0)}KB/s`,
    ),
  ].join("\n");

  return (
    <span className="app-header__mode hidden items-center gap-2 sm:inline-flex" title={title}>
      <span aria-hidden className={`app-header__mode-dot${down.length ? " app-header__mode-dot--down" : ""}`} />
      {down.length > 0
        ? `${down[0].name} down`
        : gpu
          ? `GPU ${gpu.utilization_pct}% · ${gbLabel(gpu.vram_used_mb, gpu.vram_total_mb)}`
          : null}
    </span>
  );
}
