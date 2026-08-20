"use client";

import Link from "next/link";
import { Check, CircleAlert, Cpu, HardDrive, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";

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

interface SettingsSystemPanelProps {
  installedChatModels: number;
  imageModelCount: number;
  installedImageModels: number;
  videoModelCount: number;
  installedVideoModels: number;
}

function formatMemory(mb: number) {
  return `${(mb / 1024).toFixed(1)} GB`;
}

function formatServiceName(name: string) {
  return name.replace(/[-_]/g, " ");
}

export function SettingsSystemPanel({
  installedChatModels,
  imageModelCount,
  installedImageModels,
  videoModelCount,
  installedVideoModels,
}: SettingsSystemPanelProps) {
  const [health, setHealth] = useState<SystemHealth | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const response = await fetch("/api/system/health/web", { cache: "no-store" });
      const payload = (await response.json().catch(() => null)) as SystemHealth | { error?: string } | null;
      if (!response.ok) throw new Error(payload && "error" in payload ? payload.error : "local services unavailable");
      setHealth(payload as SystemHealth);
      setError(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "local services unavailable");
      setHealth(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void refresh(), 0);
    return () => window.clearTimeout(timer);
  }, [refresh]);

  const downServices = health?.containers.filter((service) => service.status === "down") ?? [];
  const gpu = health?.gpu[0] ?? null;
  const hasHealth = health !== null;

  return (
    <Card className="gap-0 overflow-hidden py-0 lg:sticky lg:top-6">
      <div className="flex items-start justify-between gap-3 border-b px-4 py-4">
        <div>
          <h2 className="font-display text-base font-semibold tracking-[-0.015em]">Local system</h2>
          <p className="mt-1 text-sm leading-relaxed text-muted-foreground">A read-only view of the services and models on this computer.</p>
        </div>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="min-h-11 min-w-11"
          onClick={() => void refresh()}
          disabled={loading}
          aria-label="Refresh local system status"
          title="Refresh status"
        >
          <RefreshCw className={loading ? "animate-spin" : undefined} />
        </Button>
      </div>

      <div className="divide-y">
        <div className="px-4 py-4">
          <div className="flex items-center justify-between gap-3">
            <span className="flex items-center gap-2 text-sm font-medium"><Cpu className="size-4 text-muted-foreground" /> Services</span>
            {hasHealth && downServices.length === 0 ? (
              <Badge variant="secondary" className="gap-1 font-mono text-[11px]"><Check className="size-3" /> ready</Badge>
            ) : (
              <Badge variant={error || downServices.length ? "destructive" : "secondary"} className="gap-1 font-mono text-[11px]">
                <CircleAlert className="size-3" /> {loading ? "checking" : "attention"}
              </Badge>
            )}
          </div>
          {loading && <p role="status" className="mt-2 text-xs text-muted-foreground">checking Ollama and ComfyUI…</p>}
          {error && !loading && <p role="alert" className="mt-2 text-xs text-destructive">{error}</p>}
          {downServices.length > 0 && (
            <p className="mt-2 text-xs text-destructive">{downServices.map((service) => formatServiceName(service.name)).join(", ")} unavailable.</p>
          )}
          {health && health.containers.length > 0 && (
            <ul className="mt-3 space-y-2 text-xs text-muted-foreground">
              {health.containers.map((service) => (
                <li key={service.name} className="flex items-center justify-between gap-3">
                  <span>{formatServiceName(service.name)}</span>
                  <span className={service.status === "healthy" ? "text-foreground" : "text-destructive"}>{service.status}</span>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="px-4 py-4">
          <div className="flex items-center justify-between gap-3">
            <span className="flex items-center gap-2 text-sm font-medium"><HardDrive className="size-4 text-muted-foreground" /> GPU headroom</span>
            <span className="font-mono text-xs text-muted-foreground">{gpu ? `${gpu.utilization_pct}% busy` : "not reported"}</span>
          </div>
          {gpu ? (
            <div className="mt-3 space-y-2">
              <div className="flex justify-between gap-3 text-xs text-muted-foreground">
                <span className="truncate" title={gpu.name}>{gpu.name}</span>
                <span className="shrink-0">{formatMemory(gpu.vram_used_mb)} / {formatMemory(gpu.vram_total_mb)}</span>
              </div>
              <div className="h-1.5 overflow-hidden rounded-full bg-muted" aria-label={`VRAM usage ${gpu.vram_used_mb} of ${gpu.vram_total_mb} megabytes`} role="img">
                <div className="h-full rounded-full bg-primary transition-[width] duration-300" style={{ width: `${Math.min(100, Math.max(0, (gpu.vram_used_mb / Math.max(1, gpu.vram_total_mb)) * 100))}%` }} />
              </div>
              <p className="text-xs text-muted-foreground">{gpu.temp_c}°C · model downloads and generation share this GPU.</p>
            </div>
          ) : (
            <p className="mt-2 text-xs text-muted-foreground">GPU telemetry appears when the local health service can report it.</p>
          )}
        </div>

        <div className="px-4 py-4">
          <div className="flex items-center justify-between gap-3">
            <span className="flex items-center gap-2 text-sm font-medium"><HardDrive className="size-4 text-muted-foreground" /> Model library</span>
            <Link href="/settings?section=models" className="text-xs font-medium text-primary underline-offset-4 hover:underline">manage</Link>
          </div>
          <dl className="mt-3 grid grid-cols-3 gap-2 text-xs">
            <div className="min-w-0"><dt className="text-muted-foreground">Chat</dt><dd className="mt-1 font-mono text-foreground">{installedChatModels}</dd></div>
            <div className="min-w-0"><dt className="text-muted-foreground">Image</dt><dd className="mt-1 font-mono text-foreground">{installedImageModels}/{imageModelCount}</dd></div>
            <div className="min-w-0"><dt className="text-muted-foreground">Video</dt><dd className="mt-1 font-mono text-foreground">{installedVideoModels}/{videoModelCount}</dd></div>
          </dl>
        </div>
      </div>
    </Card>
  );
}
