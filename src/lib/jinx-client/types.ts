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

export type JinxStorageMode = "desktop" | "self-hosted";
export type JinxLibraryLayout = "unconfigured" | "new" | "empty" | "ready" | "self-hosted" | "invalid";

export interface JinxLibraryValidation {
  valid: boolean;
  path: string | null;
  status: string;
  detail: string;
  exists: boolean;
  marker_valid: boolean;
  writable: boolean;
}

export interface JinxStorageMove {
  status: "idle" | "interrupted" | "resumable";
  move_id: string | null;
  target_root: string | null;
  phase: string | null;
}

export interface JinxStorageStatus {
  mode: JinxStorageMode;
  configured: boolean;
  root: string | null;
  layout: JinxLibraryLayout;
  validation?: JinxLibraryValidation;
  image_count: number;
  video_count: number;
  media_bytes: number;
  free_bytes: number | null;
  required_bytes: number;
  move: JinxStorageMove;
}

export interface JinxStorageMoveStatus {
  status: "queued" | "running" | "paused" | "done" | "error" | "cancelled" | "interrupted";
  progress: number | null;
  status_text: string | null;
  error: string | null;
  move: JinxStorageMove;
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
  status: "queued" | "running" | "paused" | "done" | "error" | "cancelled" | "interrupted";
  progress: number | null;
  bytes_done?: number;
  bytes_total?: number | null;
  speed_bps?: number | null;
  eta_seconds?: number | null;
  status_text: string | null;
  error: string | null;
}

/**
 * Product-facing model metadata.  Keeping this shape in the client contract
 * means workspace components do not need to import the server-only API
 * module when they are rendered by the future desktop entry point.
 */
export interface JinxModelInfo {
  key: string;
  label: string;
  hint: string | null;
  type: string | null;
  lora_family?: string | null;
  installed: boolean;
  size_gb: number | null;
  license: "open" | "gated-hf" | "gated-civitai" | null;
  license_note: string | null;
  source_url: string | null;
  downloadable: boolean;
  capabilities: string[];
  negative_prompt_supported: boolean;
  default_negative_prompt: string | null;
}

export interface JinxLoraSelection {
  id: string;
  strength: number;
  region?: "global" | "left" | "right" | "top" | "bottom";
}

export interface JinxImageLoraInfo {
  id: string;
  label: string;
  family: "sdxl" | "illustrious" | "flux" | "unconfigured";
  trigger_words: string[];
  default_strength: number;
  installed: boolean;
  compatible_model_keys: string[];
  created_at: string;
  updated_at: string;
}

export interface JinxImageLoraList {
  loras: JinxImageLoraInfo[];
  max_stack_size: number;
}

export type JinxModelAssetKind = "image" | "video" | "lora";
export type JinxModelAssetOwnership = "managed" | "connected";
export type JinxModelAssetMetadataStatus = "supported" | "imported" | "unavailable" | "missing";

export interface JinxModelAssetFile {
  relative_path: string;
  sha256: string;
  size_bytes: number;
}

export interface JinxModelAsset {
  id: string;
  kind: JinxModelAssetKind | "chat";
  key: string;
  label: string;
  version: string | null;
  source_url: string | null;
  source_revision: string | null;
  license_identifier: string | null;
  license_url: string | null;
  attribution: string | null;
  ownership: JinxModelAssetOwnership;
  root_path: string;
  files: JinxModelAssetFile[];
  content_identity: Record<string, unknown>;
  capabilities: string[];
  hardware: Record<string, unknown>;
  metadata_status: JinxModelAssetMetadataStatus;
  lora_family: string | null;
  base_model_key: string | null;
  trigger_words: string[];
  default_strength: number | null;
  verified: boolean;
  missing_files: string[];
  mismatched_files: string[];
  size_bytes: number;
  verified_bytes: number;
}

export interface JinxModelAssetImportResult {
  root_path: string;
  kind: JinxModelAssetKind;
  files_scanned: number;
  skipped_paths: string[];
  assets: JinxModelAsset[];
  duplicates: Array<{ asset: JinxModelAsset; reason: string }>;
}

export interface JinxModelAssetRemovalPreview {
  asset: JinxModelAsset;
  references: Array<{ type: string; label: string }>;
  can_remove: boolean;
  can_delete_files: boolean;
  file_removal_note: string;
}

export interface JinxModelAssetMoveState {
  status: string;
  move_id: string | null;
  job_id: string | null;
  asset_id: string | null;
  source_root: string | null;
  target_root: string | null;
  phase: string | null;
  files_done: number;
  files_total: number;
}

export interface JinxModelAssetMoveStatus {
  status: JinxDownloadJobStatus;
  progress: number | null;
  bytes_done: number;
  bytes_total: number | null;
  status_text: string | null;
  error: string | null;
  move: JinxModelAssetMoveState;
}

export interface JinxMcpServerConfig {
  name: string;
  url: string;
  enabled: boolean;
  /** Opaque native credential reference; the secret never enters settings. */
  credentialRef?: string | null;
}

export type JinxCredentialKind = "huggingFace" | "mcp";

export interface JinxCredentialReference {
  kind: JinxCredentialKind;
  id: string;
}

export interface JinxCredentialInput extends JinxCredentialReference {
  secret: string;
}

export interface JinxCredentialMetadata {
  reference: JinxCredentialReference;
  updatedAtUnixMs: number | null;
}

/** Product-facing settings shape shared by web and desktop workspaces. */
export interface JinxSettings {
  name: string;
  tagline: string;
  systemPrompt: string;
  /** Always empty in desktop mode; native storage never returns secrets to JS. */
  hfToken: string;
  chatModel: string;
  imageModel: string;
  videoModel: string;
  internetEnabled: boolean;
  mcpServers: JinxMcpServerConfig[];
  toolRouterModel: string;
  defaultCharacterId: string | null;
}

export type JinxCredentialStore = "self-hosted" | "windows-credential-manager" | "unavailable";

export interface JinxSettingsCapabilities {
  /** Mobile pairing is intentionally unavailable in the desktop beta. */
  mobilePairing: boolean;
  /** The store used for Hugging Face credentials. */
  credentialStore: JinxCredentialStore;
  /** The store used for MCP credentials. */
  mcpCredentialStore: JinxCredentialStore;
}

export interface JinxSettingsUpdate {
  name: string;
  tagline: string;
  systemPrompt: string;
  hfToken: string;
  chatModel: string;
  imageModel: string;
  videoModel: string;
  internetEnabled: boolean;
  mcpServers: JinxMcpServerConfig[];
  toolRouterModel: string;
}

export interface JinxCharacterInput {
  name: string;
  role: string;
  goal: string;
  backstory?: string;
  style_instructions?: string;
  model_override?: string | null;
  allow_web_search?: boolean;
  allow_web_fetch?: boolean;
  allowed_mcp_urls?: string[];
  lora_defaults?: Record<string, JinxLoraSelection[]>;
}

export interface JinxCharacterNote {
  id: string;
  character_id: string;
  type: "memory" | "lore";
  title: string;
  keywords: string;
  content: string;
  normalized_hash: string;
  source_session_id: string | null;
  auto_generated: boolean;
  created_at: string;
  updated_at: string;
}

export interface JinxSystemHealth {
  gpu: DiagnosticGpu[];
  containers: Array<{
    name: string;
    status: "healthy" | "down";
  }>;
}

export interface JinxDeviceInfo {
  id: string;
  name: string;
  created_at: string;
  last_seen_at: string;
  revoked: boolean;
}

export interface JinxPairingStart {
  code: string;
  expires_at: string;
  /** Present only for self-hosted LAN/Tailscale pairing. */
  host?: string | null;
}

export type JinxModelKind = "image" | "video" | "chat";

export interface JinxModelDownloadStatus {
  status: "queued" | "running" | "paused" | "done" | "error" | "cancelled" | "interrupted";
  progress: number | null;
  bytes_done?: number;
  bytes_total?: number | null;
  speed_bps?: number | null;
  eta_seconds?: number | null;
  status_text: string | null;
  error: string | null;
}

export type JinxDownloadJobStatus = "queued" | "running" | "paused" | "done" | "error" | "cancelled" | "interrupted";

export interface JinxDownloadQueueJob {
  id: string;
  kind: string;
  model: string | null;
  display_name: string;
  source: string | null;
  license: string | null;
  status: JinxDownloadJobStatus;
  progress: number | null;
  bytes_done: number;
  bytes_total: number | null;
  speed_bps: number | null;
  eta_seconds: number | null;
  status_text: string | null;
  error: string | null;
  resumable: boolean;
  can_pause: boolean;
  can_resume: boolean;
  can_cancel: boolean;
  can_retry: boolean;
  can_remove: boolean;
  created_at: string;
  updated_at: string;
}

export interface JinxDownloadQueueSnapshot {
  jobs: JinxDownloadQueueJob[];
  active_job_count: number;
  active_transfer_count: number;
}

export type JinxJobStatus = "queued" | "running" | "done" | "error" | "cancelled" | "interrupted";

export interface JinxImageJob {
  job_id: string;
  warning?: string | null;
}

export interface JinxImageJobStatus {
  status: JinxJobStatus;
  error: string | null;
  status_text: string | null;
  progress: number | null;
}

export interface JinxChatImageResult {
  generation_id: string;
  prompt: string;
  model: string;
  image_base64: string;
  mode?: "text-to-image" | "image-to-image";
  reference_status?: string | null;
  reference_message?: string | null;
}

export interface JinxChatVideoResult {
  generation_id: string;
  prompt: string;
  model: string;
}

export interface ChatAttachment {
  kind: "image" | "video";
  generation_id: string;
  prompt: string;
  model: string;
  mode?: "text-to-image" | "image-to-image";
  source?: string;
  reference_status?: string | null;
  reference_message?: string | null;
}

export interface ChatInputImage {
  name: string;
  mime_type: string;
  source_generation_id?: string;
}

export interface ChatInputAttachments {
  kind: "input_images";
  images: ChatInputImage[];
}

export interface ChatRequestAttachment {
  dataBase64: string;
  name?: string;
  mimeType?: string;
  sourceGenerationId?: string;
}

export interface ChatRequestOptions {
  allowImageGeneration?: boolean;
  imageModel?: string;
  videoModel?: string;
  imageMode?: "auto" | "chat" | "image_generate" | "image_edit" | "video_generate";
  attachments?: ChatRequestAttachment[];
}

export interface ChatReply {
  reply: string;
  backend?: string;
  model?: string;
  image?: JinxChatImageResult | null;
  video?: JinxChatVideoResult | null;
  image_error?: string | null;
  video_error?: string | null;
  title?: string | null;
  mode?: "chat" | "image_generate" | "image_edit" | "video_generate";
  character_id?: string | null;
  character_name?: string | null;
  memory_changed?: boolean;
}

export interface ChatSession {
  id: string;
  title: string;
  updated_at: string;
  model: string;
  workflow: string;
  pinned: boolean;
  snippet?: string | null;
  internet_enabled?: boolean | null;
  character_id?: string | null;
  character_name?: string | null;
  character_locked?: boolean;
  temperature?: number;
  max_output_tokens?: number;
}

export interface ChatMessage {
  role: string;
  message: string;
  created_at: string;
  attachment?: ChatAttachment | ChatInputAttachments | null;
}

export interface ChatSessionDetail {
  messages: ChatMessage[];
  model: string;
  workflow?: string;
  internet_enabled?: boolean | null;
  character_id?: string | null;
  character_name?: string | null;
  character_locked?: boolean;
  temperature: number;
  max_output_tokens: number;
}

export interface ChatSessionCreateResult {
  session_id: string;
  model: string;
  workflow: string;
  internet_enabled?: boolean | null;
  character_id?: string | null;
  character_name?: string | null;
  character_locked?: boolean;
  temperature: number;
  max_output_tokens: number;
}

export interface ChatSessionUpdate {
  model?: string;
  title?: string;
  pinned?: boolean;
  workflow?: string;
  internetEnabled?: boolean | null;
  characterId?: string | null;
  temperature?: number;
  maxOutputTokens?: number;
}

export interface ChatStreamInput {
  sessionId: string;
  message: string;
  context?: string;
  options?: ChatRequestOptions;
}

export type ChatStreamEvent =
  | { kind: "status"; status: string; raw: Record<string, unknown> }
  | { kind: "token"; token: string; raw: Record<string, unknown> }
  | { kind: "complete"; reply: ChatReply; raw: Record<string, unknown> }
  | { kind: "error"; error: string; raw: Record<string, unknown> }
  | { kind: "message"; raw: Record<string, unknown> };

export interface ChatStreamHandlers {
  onEvent?: (event: ChatStreamEvent) => void;
  onStatus?: (status: string) => void;
  onToken?: (token: string) => void;
}

export interface JinxCharacterInfo {
  id: string;
  user_id: string;
  name: string;
  role: string;
  goal: string;
  backstory: string;
  style_instructions: string;
  model_override: string | null;
  allow_web_search: boolean;
  allow_web_fetch: boolean;
  allowed_mcp_urls: string[];
  lora_defaults: Record<string, JinxLoraSelection[]>;
  import_source: string | null;
  avatar_updated_at: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface CharacterImportContextInput {
  assistant_name: string;
  persona: string;
  memories: string[];
  lore: Array<{ id: string; title: string; keywords: string; content: string }>;
  active_session_id?: string;
}

export interface CharacterImportContextResult {
  character: JinxCharacterInfo;
  created: boolean;
  attached: boolean;
}
