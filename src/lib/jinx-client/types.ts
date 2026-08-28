export interface ArchiveGeneration {
  id: string;
  kind: "image" | "video";
  model: string;
  prompt: string;
  created_at: string;
  job_id?: string | null;
  parent_id?: string | null;
  operation?: string | null;
}

export const DESKTOP_HANDSHAKE_CONTRACT_VERSION = 1 as const;

export type DesktopComponentName = "api" | "ollama" | "comfyui";
export type DesktopComponentStatus = "healthy" | "degraded" | "unavailable";

export interface DesktopComponentHealth {
  status: DesktopComponentStatus;
  detail?: string | null;
}

export type DesktopCapabilityName = "chat" | "image" | "video";
export type DesktopCapabilityStatus = "supported" | "limited" | "unavailable";

export interface DesktopCapabilitySupport {
  status: DesktopCapabilityStatus;
  reason?: string | null;
}

export interface DesktopHandshake {
  contract_version: typeof DESKTOP_HANDSHAKE_CONTRACT_VERSION;
  api_version: string;
  runtime_manifest_version: string;
  components: Record<DesktopComponentName, DesktopComponentHealth>;
  capabilities: Record<DesktopCapabilityName, DesktopCapabilitySupport>;
}

export interface DiagnosticGpu {
  index: number;
  name: string;
  utilization_pct: number;
  vram_used_mb: number;
  vram_total_mb: number;
  temp_c: number;
}

export interface DiagnosticService {
  name: string;
  status: DesktopComponentStatus;
  detail?: string | null;
}

export interface DiagnosticFailure {
  id: string;
  kind: string;
  status: "error" | "cancelled" | "interrupted";
  message: string;
  occurred_at: string;
  fingerprint: string;
}

export interface DiagnosticAction {
  id: string;
  label: string;
  status: "supported" | "unavailable";
  description: string;
  reason?: string | null;
  component?: string | null;
}

export interface DiagnosticsSnapshot {
  contract_version: 1;
  collected_at: string;
  handshake: DesktopHandshake;
  health: {
    gpu: DiagnosticGpu[];
    services: DiagnosticService[];
  };
  failures: DiagnosticFailure[];
  actions: DiagnosticAction[];
  system: {
    os: string;
    os_release: string;
    python: string;
    gpu_count: number;
  };
}
