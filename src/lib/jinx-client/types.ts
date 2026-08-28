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
