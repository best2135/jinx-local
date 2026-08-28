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

export type BackupModelKind = "chat" | "image" | "video" | "unknown";

export interface BackupModelReference {
  kind: BackupModelKind;
  key: string;
}

export interface BackupReview {
  format: "jinx-backup";
  version: number;
  created_at: string;
  schema_version: number;
  includes_media: boolean;
  tables: Record<string, number>;
  model_references: BackupModelReference[];
  media_files: number;
  media_bytes: number;
  missing_media: number;
  checksums_verified: boolean;
}

export interface BackupImportResult {
  inserted: Record<string, number>;
  media_imported: number;
  media_skipped: number;
  review: BackupReview;
  message: string;
}

export type ModelCatalogStatus = "verified" | "unavailable" | "invalid" | "stale";
export type ModelCatalogEntryStatus = "downloadable" | "terms-required" | "import-only" | "unavailable";
export type ModelCatalogEntryAction = "download" | "review-terms" | "import-manually" | "unavailable";
export type ModelCatalogKind = "chat" | "image" | "video" | "lora";

export interface ModelCatalogSource {
  provider: string;
  url: string | null;
  revision: string | null;
}

export interface ModelCatalogFile {
  id: string;
  url: string | null;
  filename: string;
  subfolder: string;
  sha256: string | null;
  size_bytes: number | null;
}

export interface ModelCatalogLicense {
  identifier: string | null;
  url: string | null;
  acceptance_required: boolean;
}

export interface ModelCatalogRights {
  commercial_use: "allowed" | "restricted" | "unknown";
  redistribution: "allowed" | "upstream-terms" | "not-granted" | "unknown";
  terms_url: string;
}

export interface ModelCatalogEntry {
  key: string;
  kind: ModelCatalogKind;
  label: string;
  version: string | null;
  capabilities: string[];
  source: ModelCatalogSource | null;
  files: ModelCatalogFile[];
  license: ModelCatalogLicense | null;
  rights: ModelCatalogRights | null;
  attribution: string | null;
  acquisition: {
    mode: "direct" | "gated-user-authorized" | "browser-manual" | "blocked";
    requires_user_acceptance: boolean;
    mirror_policy: "forbidden" | "upstream-only" | "allowed-after-audit";
  };
  hardware: {
    min_vram_gb: number | null;
    recommended_vram_gb: number | null;
    gpu_vendor: string;
    architectures: string[];
  };
  storage: {
    download_size_bytes: number | null;
    install_size_bytes: number | null;
    library_subfolder: string | null;
  };
  update: {
    strategy: "pinned-hash";
    material_change_requires_acceptance: boolean;
    previous_version: string | null;
  };
  provenance: { status: "audited" | "example-only"; notes: string };
  status: ModelCatalogEntryStatus;
  action: ModelCatalogEntryAction;
  downloadable: boolean;
  blocked_reasons: string[];
  acceptance: {
    required: boolean;
    accepted: boolean;
    accepted_at: string | null;
    fingerprint: string;
  };
  installed: boolean;
}

export interface ModelCatalogSnapshot {
  status: ModelCatalogStatus;
  catalog_id: string | null;
  catalog_version: string | null;
  verified_at: string | null;
  entries: ModelCatalogEntry[];
  error: string | null;
}

export interface ModelCatalogAcceptance {
  key: string;
  accepted: boolean;
  accepted_at: string;
  fingerprint: string;
}

export interface ModelCatalogDownloadStatus {
  status: "queued" | "running" | "done" | "error" | "cancelled" | "interrupted";
  progress: number | null;
  status_text: string | null;
  error: string | null;
}
