import { consumeChatStream } from "./chat-stream";
import { createTauriCredentialPort, createUnavailableCredentialPort, type CredentialInvoker } from "./credentials";
import { JinxClientError } from "./errors";
import type { ArchiveOperationName, JinxClient } from "./port";
import { fromSettingsWire, toSettingsWire, type SettingsWireResponse } from "./settings-contract";
import {
  type ArchiveGeneration,
  type BackupImportResult,
  type BackupReview,
  type CharacterImportContextInput,
  type CharacterImportContextResult,
  type ChatReply,
  type ChatRequestAttachment,
  type ChatSession,
  type ChatSessionCreateResult,
  type ChatSessionDetail,
  type ChatSessionUpdate,
  type ChatStreamHandlers,
  type ChatStreamInput,
  DESKTOP_HANDSHAKE_CONTRACT_VERSION,
  type DesktopCapabilityName,
  type DesktopCapabilityStatus,
  type DesktopComponentName,
  type DesktopComponentStatus,
  type DesktopHandshake,
  type DiagnosticsSnapshot,
  type JinxCharacterInput,
  type JinxCharacterInfo,
  type JinxCharacterNote,
  type JinxDownloadQueueSnapshot,
  type JinxLibraryValidation,
  type JinxImageLoraInfo,
  type JinxImageJob,
  type JinxImageJobStatus,
  type JinxImageLoraList,
  type JinxModelAsset,
  type JinxModelAssetImportResult,
  type JinxModelAssetKind,
  type JinxModelAssetMoveStatus,
  type JinxModelAssetRemovalPreview,
  type JinxModelDownloadStatus,
  type JinxModelKind,
  type JinxModelInfo,
  type JinxSettingsUpdate,
  type JinxStorageMoveStatus,
  type JinxStorageStatus,
  type JinxSystemHealth,
  type ModelCatalogAcceptance,
  type ModelCatalogDownloadStatus,
  type ModelCatalogEntryAction,
  type ModelCatalogEntryStatus,
  type ModelCatalogSnapshot,
  type ModelCatalogStatus,
} from "./types";

/** The only identity supported by the single-user FastAPI process. */
export const DESKTOP_USER_ID = "local" as const;

export type DesktopFetcher = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>;

export interface DesktopJinxEndpoint {
  /** A loopback HTTP(S) origin exposed by the Jinx-managed FastAPI process. */
  baseUrl: string;
  /** A fresh per-launch token held in memory by the desktop shell. */
  accessToken: string;
}

export interface DesktopJinxClientDependencies {
  fetcher?: DesktopFetcher;
  sleep?: (delayMs: number) => Promise<void>;
  /** Native bridge injection keeps credential commands out of the HTTP adapter. */
  credentialInvoker?: CredentialInvoker;
}

export interface DesktopJinxClientInlineOptions extends DesktopJinxEndpoint, DesktopJinxClientDependencies {}

export interface DesktopJinxClientOptions extends DesktopJinxClientDependencies {
  endpoint: DesktopJinxEndpoint;
}

interface OperationStartResponse {
  job_id: string;
}

interface JobStatusResponse {
  status: string;
  error?: string | null;
}

interface ArchiveListResponse {
  generations?: ArchiveGeneration[];
}

const OPERATION_STATUS_PATH: Record<ArchiveOperationName, "image" | "video"> = {
  upscale_image: "image",
  image_to_video: "video",
};
const OPERATION_POLL_INTERVAL_MS = 2000;

const JINX_JOB_STATUSES: readonly JinxImageJobStatus["status"][] = [
  "queued",
  "running",
  "done",
  "error",
  "cancelled",
  "interrupted",
];
const MODEL_DOWNLOAD_STATUSES: readonly JinxModelDownloadStatus["status"][] = [
  "queued",
  "running",
  "paused",
  "done",
  "error",
  "cancelled",
  "interrupted",
];
const DOWNLOAD_QUEUE_STATUSES = ["queued", "running", "paused", "done", "error", "cancelled", "interrupted"] as const;
const MODEL_CATALOG_STATUSES: readonly ModelCatalogStatus[] = ["verified", "unavailable", "invalid", "stale"];
const MODEL_CATALOG_ENTRY_STATUSES: readonly ModelCatalogEntryStatus[] = [
  "downloadable",
  "terms-required",
  "import-only",
  "unavailable",
];
const MODEL_CATALOG_ENTRY_ACTIONS: readonly ModelCatalogEntryAction[] = [
  "download",
  "review-terms",
  "import-manually",
  "unavailable",
];
const MODEL_CATALOG_JOB_STATUSES: readonly ModelCatalogDownloadStatus["status"][] = [
  "queued",
  "running",
  "paused",
  "done",
  "error",
  "cancelled",
  "interrupted",
];
const DESKTOP_COMPONENTS: readonly DesktopComponentName[] = ["api", "ollama", "comfyui"];
const DESKTOP_CAPABILITIES: readonly DesktopCapabilityName[] = ["chat", "image", "video"];
const DESKTOP_COMPONENT_STATUSES: readonly DesktopComponentStatus[] = ["healthy", "degraded", "unavailable"];
const DESKTOP_CAPABILITY_STATUSES: readonly DesktopCapabilityStatus[] = ["supported", "limited", "unavailable"];

function invalidEndpoint(message: string): never {
  throw new JinxClientError(message, null);
}

function isLoopbackHost(hostname: string): boolean {
  const host = hostname.toLowerCase().replace(/^\[/, "").replace(/\]$/, "");
  if (host === "localhost" || host === "::1") return true;

  const octets = host.split(".");
  if (octets.length !== 4 || octets.some((octet) => !/^\d+$/.test(octet))) return false;
  const values = octets.map(Number);
  return values[0] === 127 && values.every((value) => value >= 0 && value <= 255);
}

/**
 * Validate and normalize the URL portion of a desktop endpoint.
 *
 * This is deliberately syntactic: accepting an arbitrary hostname and doing
 * a DNS lookup here would add a rebinding race to the desktop trust seam.
 * The managed process therefore uses an explicit loopback literal or
 * `localhost` only.
 */
export function validateDesktopEndpoint(endpoint: unknown): string {
  if (!endpoint || typeof endpoint !== "object" || typeof (endpoint as { baseUrl?: unknown }).baseUrl !== "string") {
    return invalidEndpoint("desktop endpoint must include a base URL");
  }

  const rawBaseUrl = (endpoint as { baseUrl: string }).baseUrl.trim();
  if (!rawBaseUrl) return invalidEndpoint("desktop endpoint base URL cannot be empty");

  let parsed: URL;
  try {
    parsed = new URL(rawBaseUrl);
  } catch {
    return invalidEndpoint("desktop endpoint base URL is invalid");
  }

  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return invalidEndpoint("desktop endpoint must use HTTP or HTTPS");
  }
  if (!isLoopbackHost(parsed.hostname)) {
    return invalidEndpoint("desktop endpoint must target loopback");
  }
  if (parsed.username || parsed.password || parsed.search || parsed.hash) {
    return invalidEndpoint("desktop endpoint cannot contain credentials, query, or fragment data");
  }

  const path = parsed.pathname.replace(/\/+$/, "");
  return `${parsed.origin}${path}`;
}

function validateAccessToken(endpoint: unknown): string {
  if (!endpoint || typeof endpoint !== "object" || typeof (endpoint as { accessToken?: unknown }).accessToken !== "string") {
    return invalidEndpoint("desktop endpoint must include an access token");
  }
  const token = (endpoint as { accessToken: string }).accessToken.trim();
  if (!token) return invalidEndpoint("desktop endpoint access token cannot be empty");
  return token;
}

function withQuery(path: string, values: Record<string, string | boolean | undefined>): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (value !== undefined) params.set(key, String(value));
  }
  const query = params.toString();
  return query ? `${path}?${query}` : path;
}

function redactSecret(value: string, secret: string): string {
  return value.replaceAll(secret, "<redacted>");
}

function rethrowAbort(cause: unknown, secret: string): never {
  if (!(cause instanceof Error) || cause.name !== "AbortError") throw cause;
  const message = redactSecret(cause.message, secret);
  if (message === cause.message) throw cause;
  const redacted = new Error(message);
  redacted.name = "AbortError";
  throw redacted;
}

function errorMessage(payload: unknown, fallback: string, secret: string): string {
  if (!payload || typeof payload !== "object") return fallback;
  const candidate = payload as { detail?: unknown; error?: unknown; message?: unknown };
  const message = [candidate.detail, candidate.error, candidate.message].find(
    (value): value is string => typeof value === "string" && value.trim().length > 0,
  );
  return redactSecret(message ?? fallback, secret);
}

function parseDesktopHandshake(payload: unknown): DesktopHandshake {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new JinxClientError("invalid desktop handshake response", null);
  }

  const candidate = payload as Record<string, unknown>;
  if (candidate.contract_version !== DESKTOP_HANDSHAKE_CONTRACT_VERSION) {
    throw new JinxClientError(
      `unsupported desktop handshake contract version: ${String(candidate.contract_version)}`,
      null,
    );
  }
  if (typeof candidate.api_version !== "string" || !candidate.api_version.trim()) {
    throw new JinxClientError("invalid desktop handshake API version", null);
  }
  if (typeof candidate.runtime_manifest_version !== "string" || !candidate.runtime_manifest_version.trim()) {
    throw new JinxClientError("invalid desktop handshake runtime manifest version", null);
  }

  const components = candidate.components;
  if (!components || typeof components !== "object" || Array.isArray(components)) {
    throw new JinxClientError("invalid desktop handshake component health", null);
  }
  for (const name of DESKTOP_COMPONENTS) {
    const component = (components as Record<string, unknown>)[name];
    if (
      !component ||
      typeof component !== "object" ||
      Array.isArray(component) ||
      !DESKTOP_COMPONENT_STATUSES.includes((component as { status?: unknown }).status as DesktopComponentStatus)
    ) {
      throw new JinxClientError(`invalid desktop handshake component status for ${name}`, null);
    }
  }

  const capabilities = candidate.capabilities;
  if (!capabilities || typeof capabilities !== "object" || Array.isArray(capabilities)) {
    throw new JinxClientError("invalid desktop handshake capabilities", null);
  }
  for (const name of DESKTOP_CAPABILITIES) {
    const capability = (capabilities as Record<string, unknown>)[name];
    if (
      !capability ||
      typeof capability !== "object" ||
      Array.isArray(capability) ||
      !DESKTOP_CAPABILITY_STATUSES.includes((capability as { status?: unknown }).status as DesktopCapabilityStatus)
    ) {
      throw new JinxClientError(`invalid desktop handshake capability status for ${name}`, null);
    }
  }

  return candidate as unknown as DesktopHandshake;
}

function parseImageJob(payload: unknown): JinxImageJob {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new JinxClientError("invalid image job response", null);
  }
  const candidate = payload as Record<string, unknown>;
  if (typeof candidate.job_id !== "string" || !candidate.job_id) {
    throw new JinxClientError("invalid image job id", null);
  }
  if (candidate.warning !== undefined && candidate.warning !== null && typeof candidate.warning !== "string") {
    throw new JinxClientError("invalid image job warning", null);
  }
  return candidate as unknown as JinxImageJob;
}

function parseImageJobStatus(payload: unknown): JinxImageJobStatus {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new JinxClientError("invalid image job status", null);
  }
  const candidate = payload as Record<string, unknown>;
  if (!JINX_JOB_STATUSES.includes(candidate.status as JinxImageJobStatus["status"])) {
    throw new JinxClientError("invalid image job status", null);
  }
  return candidate as unknown as JinxImageJobStatus;
}

function parseModelDownloadStatus(payload: unknown): JinxModelDownloadStatus {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new JinxClientError("invalid model download status", null);
  }
  const candidate = payload as Record<string, unknown>;
  if (!MODEL_DOWNLOAD_STATUSES.includes(candidate.status as JinxModelDownloadStatus["status"])) {
    throw new JinxClientError("invalid model download status", null);
  }
  return candidate as unknown as JinxModelDownloadStatus;
}

function parseDownloadQueue(payload: unknown): JinxDownloadQueueSnapshot {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new JinxClientError("invalid download queue response", null);
  }
  const candidate = payload as Record<string, unknown>;
  if (!Array.isArray(candidate.jobs)) {
    throw new JinxClientError("invalid download queue jobs", null);
  }
  for (const job of candidate.jobs) {
    if (!job || typeof job !== "object" || Array.isArray(job)) {
      throw new JinxClientError("invalid download queue job", null);
    }
    const item = job as Record<string, unknown>;
    if (typeof item.id !== "string" || !DOWNLOAD_QUEUE_STATUSES.includes(item.status as typeof DOWNLOAD_QUEUE_STATUSES[number])) {
      throw new JinxClientError("invalid download queue job status", null);
    }
  }
  if (typeof candidate.active_job_count !== "number" || typeof candidate.active_transfer_count !== "number") {
    throw new JinxClientError("invalid download queue activity counts", null);
  }
  return candidate as unknown as JinxDownloadQueueSnapshot;
}

function parseModelCatalogSnapshot(payload: unknown): ModelCatalogSnapshot {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new JinxClientError("invalid model catalog response", null);
  }
  const candidate = payload as Record<string, unknown>;
  if (!MODEL_CATALOG_STATUSES.includes(candidate.status as ModelCatalogStatus)) {
    throw new JinxClientError("invalid model catalog status", null);
  }
  if (!Array.isArray(candidate.entries)) {
    throw new JinxClientError("invalid model catalog entries", null);
  }
  for (const entry of candidate.entries) {
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) {
      throw new JinxClientError("invalid model catalog entry", null);
    }
    const item = entry as Record<string, unknown>;
    if (
      typeof item.key !== "string" ||
      !MODEL_CATALOG_ENTRY_STATUSES.includes(item.status as ModelCatalogEntryStatus) ||
      !MODEL_CATALOG_ENTRY_ACTIONS.includes(item.action as ModelCatalogEntryAction)
    ) {
      throw new JinxClientError("invalid model catalog entry status", null);
    }
  }
  return candidate as unknown as ModelCatalogSnapshot;
}

function parseModelCatalogDownloadStatus(payload: unknown): ModelCatalogDownloadStatus {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new JinxClientError("invalid model catalog download status", null);
  }
  const candidate = payload as Record<string, unknown>;
  if (!MODEL_CATALOG_JOB_STATUSES.includes(candidate.status as ModelCatalogDownloadStatus["status"])) {
    throw new JinxClientError("invalid model catalog download status", null);
  }
  return candidate as unknown as ModelCatalogDownloadStatus;
}

function mapChatAttachment(attachment: ChatRequestAttachment) {
  return {
    data_base64: attachment.dataBase64,
    ...(attachment.name !== undefined ? { name: attachment.name } : {}),
    ...(attachment.mimeType !== undefined ? { mime_type: attachment.mimeType } : {}),
    ...(attachment.sourceGenerationId !== undefined ? { source_generation_id: attachment.sourceGenerationId } : {}),
  };
}

/**
 * Build a JinxClient for the Tauri frontend.
 *
 * The endpoint and token are captured in closures only. They are never put in
 * a returned object, storage API, URL, query string, or thrown error. The
 * optional fetcher/sleeper make this seam usable by desktop integration tests
 * without starting FastAPI.
 */
export function createDesktopJinxClient(endpoint: DesktopJinxEndpoint, dependencies?: DesktopJinxClientDependencies): JinxClient;
export function createDesktopJinxClient(options: DesktopJinxClientInlineOptions): JinxClient;
export function createDesktopJinxClient(options: DesktopJinxClientOptions): JinxClient;
export function createDesktopJinxClient(
  endpointOrOptions: DesktopJinxEndpoint | DesktopJinxClientInlineOptions | DesktopJinxClientOptions,
  dependencies: DesktopJinxClientDependencies = {},
): JinxClient {
  const nested = "endpoint" in endpointOrOptions;
  const endpoint = nested ? endpointOrOptions.endpoint : endpointOrOptions;
  const inlineDependencies = endpointOrOptions as unknown as DesktopJinxClientDependencies;
  const baseUrl = validateDesktopEndpoint(endpoint);
  const accessToken = validateAccessToken(endpoint);
  const fetcher = dependencies.fetcher ?? inlineDependencies.fetcher ?? globalThis.fetch;
  const sleep = dependencies.sleep ?? inlineDependencies.sleep ?? ((delayMs: number) => new Promise<void>((resolve) => setTimeout(resolve, delayMs)));
  const credentialInvoker = dependencies.credentialInvoker ?? inlineDependencies.credentialInvoker;
  const credentials = credentialInvoker ? createTauriCredentialPort(credentialInvoker) : createUnavailableCredentialPort();

  function buildUrl(path: string): string {
    return new URL(path.replace(/^\/+/, ""), `${baseUrl}/`).toString();
  }

  async function request(path: string, init?: RequestInit, fallback = "local Jinx request failed"): Promise<Response> {
    const headers = new Headers(init?.headers);
    headers.set("X-Internal-Secret", accessToken);
    let response: Response;
    try {
      response = await fetcher(buildUrl(path), { ...init, headers });
    } catch (cause) {
      if (cause instanceof Error && cause.name === "AbortError") rethrowAbort(cause, accessToken);
      const message = cause instanceof Error ? cause.message : fallback;
      throw new JinxClientError(redactSecret(message, accessToken), null);
    }
    if (!response.ok) {
      const payload = await response.json().catch(() => null);
      throw new JinxClientError(errorMessage(payload, fallback, accessToken), response.status);
    }
    return response;
  }

  async function requestJson<T>(path: string, init?: RequestInit, fallback = "local Jinx returned invalid JSON"): Promise<T> {
    const response = await request(path, init, fallback);
    try {
      return (await response.json()) as T;
    } catch {
      throw new JinxClientError(fallback, response.status);
    }
  }

  async function requestBlob(path: string, init?: RequestInit, fallback = "local Jinx returned an invalid file"): Promise<Blob> {
    const response = await request(path, init, fallback);
    try {
      return await response.blob();
    } catch {
      throw new JinxClientError(fallback, response.status);
    }
  }

  async function requestUpload<T>(path: string, file: Blob, filename: string, fallback: string): Promise<T> {
    const form = new FormData();
    form.append("file", file, filename || "jinx-backup.zip");
    return requestJson<T>(path, { method: "POST", body: form }, fallback);
  }

  return {
    async handshake() {
      const payload = await requestJson<unknown>(
        "/desktop/handshake/v1",
        undefined,
        "couldn't read the local startup handshake",
      );
      return parseDesktopHandshake(payload);
    },
    settings: {
      capabilities: {
        mobilePairing: false,
        credentialStore: credentials.available ? "windows-credential-manager" : "unavailable",
        mcpCredentialStore: credentials.available ? "windows-credential-manager" : "unavailable",
      },
      credentials,
      async get() {
        const payload = await requestJson<SettingsWireResponse>("/settings", undefined, "couldn't load settings");
        // FastAPI keeps the legacy wire field for compatibility. Desktop
        // intentionally discards it because secrets never return to JS; the
        // native bridge owns the write/delete flow and runtime injection.
        return fromSettingsWire(payload, "");
      },
      async update(input: JinxSettingsUpdate) {
        if (!credentials.available) {
          throw new JinxClientError(
            "desktop credential storage is unavailable until Windows Credential Manager integration is installed",
            501,
          );
        }
        const payload = await requestJson<SettingsWireResponse>(
          "/settings",
          {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            // HF secrets are sent only to the native credential store. The
            // desktop API receives non-secret settings and opaque MCP refs.
            body: JSON.stringify(toSettingsWire(input, { includeHfToken: false })),
          },
          "couldn't save settings",
        );
        return fromSettingsWire(payload, "");
      },
    },
    characters: {
      async list(includeArchived = false) {
        return requestJson<{ characters: JinxCharacterInfo[]; default_character_id: string | null }>(
          withQuery("/characters", { user_id: DESKTOP_USER_ID, include_archived: includeArchived }),
          undefined,
          "character service is unavailable",
        );
      },
      async create(input: JinxCharacterInput) {
        return requestJson<JinxCharacterInfo>(
          "/characters",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ user_id: DESKTOP_USER_ID, ...input }),
          },
          "character service is unavailable",
        );
      },
      async update(id: string, input: Partial<JinxCharacterInput>) {
        return requestJson<JinxCharacterInfo>(
          `/characters/${encodeURIComponent(id)}`,
          {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              user_id: DESKTOP_USER_ID,
              ...input,
              ...(Object.prototype.hasOwnProperty.call(input, "model_override")
                ? { update_model_override: true }
                : {}),
            }),
          },
          "character service is unavailable",
        );
      },
      async setDefault(id: string | null) {
        return requestJson<{ character_id: string | null }>(
          "/characters/default",
          {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ user_id: DESKTOP_USER_ID, character_id: id }),
          },
          "couldn't update the default character",
        );
      },
      async listNotes(id: string) {
        return requestJson<{ notes: JinxCharacterNote[] }>(
          withQuery(`/characters/${encodeURIComponent(id)}/notes`, { user_id: DESKTOP_USER_ID }),
          undefined,
          "couldn't load character notes",
        );
      },
      async createNote(id: string, input) {
        return requestJson<JinxCharacterNote>(
          `/characters/${encodeURIComponent(id)}/notes`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ user_id: DESKTOP_USER_ID, ...input }),
          },
          "couldn't save character note",
        );
      },
      async updateNote(id: string, noteId: string, input) {
        return requestJson<JinxCharacterNote>(
          `/characters/${encodeURIComponent(id)}/notes/${encodeURIComponent(noteId)}`,
          {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ user_id: DESKTOP_USER_ID, ...input }),
          },
          "couldn't save character note",
        );
      },
      async deleteNote(id: string, noteId: string) {
        return requestJson<{ ok: boolean }>(
          withQuery(`/characters/${encodeURIComponent(id)}/notes/${encodeURIComponent(noteId)}`, { user_id: DESKTOP_USER_ID }),
          { method: "DELETE" },
          "couldn't delete character note",
        );
      },
      async archive(id: string) {
        return requestJson<JinxCharacterInfo>(
          `/characters/${encodeURIComponent(id)}/archive`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ user_id: DESKTOP_USER_ID }),
          },
          "couldn't archive character",
        );
      },
      async restore(id: string) {
        return requestJson<JinxCharacterInfo>(
          `/characters/${encodeURIComponent(id)}/restore`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ user_id: DESKTOP_USER_ID }),
          },
          "couldn't restore character",
        );
      },
      async delete(id: string) {
        return requestJson<{ ok: boolean }>(
          withQuery(`/characters/${encodeURIComponent(id)}`, { user_id: DESKTOP_USER_ID }),
          { method: "DELETE" },
          "couldn't delete character",
        );
      },
      async importContext(input) {
        return requestJson<CharacterImportContextResult>(
          "/characters/import-context",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ user_id: DESKTOP_USER_ID, ...input }),
          },
          "couldn't import saved Context",
        );
      },
      async readAvatar(id: string) {
        return requestBlob(
          withQuery(`/characters/${encodeURIComponent(id)}/avatar`, { user_id: DESKTOP_USER_ID }),
          undefined,
          "profile picture not found",
        );
      },
      async updateAvatar(id: string, data: Blob, contentType: string) {
        return requestJson<JinxCharacterInfo>(
          withQuery(`/characters/${encodeURIComponent(id)}/avatar`, { user_id: DESKTOP_USER_ID }),
          { method: "PUT", headers: { "Content-Type": contentType }, body: data },
          "couldn't update profile picture",
        );
      },
      async deleteAvatar(id: string) {
        return requestJson<JinxCharacterInfo>(
          withQuery(`/characters/${encodeURIComponent(id)}/avatar`, { user_id: DESKTOP_USER_ID }),
          { method: "DELETE" },
          "couldn't remove profile picture",
        );
      },
    },
    loras: {
      async list() {
        return requestJson<JinxImageLoraList>("/image/loras", undefined, "couldn't load image LoRAs");
      },
      async update(id, input) {
        return requestJson<JinxImageLoraInfo>(
          `/image/loras/${encodeURIComponent(id)}`,
          {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(input),
          },
          "couldn't update LoRA metadata",
        );
      },
    },
    modelAssets: {
      async list(kind?: JinxModelAssetKind) {
        const query = kind ? `?kind=${encodeURIComponent(kind)}` : "";
        return requestJson<{ assets: JinxModelAsset[] }>(
          `/desktop/model-assets${query}`,
          undefined,
          "couldn't load Model Library assets",
        );
      },
      async importFolder(path: string, kind: JinxModelAssetKind) {
        return requestJson<JinxModelAssetImportResult>(
          "/desktop/model-assets/import",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ path, kind }),
          },
          "couldn't import that model folder",
        );
      },
      async removalPreview(id: string) {
        return requestJson<JinxModelAssetRemovalPreview>(
          `/desktop/model-assets/${encodeURIComponent(id)}/removal-preview`,
          undefined,
          "couldn't inspect model removal",
        );
      },
      async remove(id: string, options = {}) {
        return requestJson<{ ok: boolean; asset_id: string; files_deleted: boolean }>(
          `/desktop/model-assets/${encodeURIComponent(id)}/remove`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ confirm: options.confirm === true, delete_files: options.deleteFiles === true }),
          },
          "couldn't remove that model asset",
        );
      },
      async move(id: string, targetRoot: string) {
        return requestJson<{ job_id: string }>(
          `/desktop/model-assets/${encodeURIComponent(id)}/move`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ target_root: targetRoot }),
          },
          "couldn't move that model asset",
        );
      },
      async resumeMove(jobId: string) {
        return requestJson<{ job_id: string }>(
          `/desktop/model-assets/move/${encodeURIComponent(jobId)}/resume`,
          { method: "POST" },
          "couldn't resume that model move",
        );
      },
      async getMoveStatus(jobId: string) {
        return requestJson<JinxModelAssetMoveStatus>(
          `/desktop/model-assets/move/status/${encodeURIComponent(jobId)}`,
          undefined,
          "couldn't check that model move",
        );
      },
      async cancelMove(jobId: string) {
        return requestJson<{ ok: boolean }>(
          `/desktop/model-assets/move/${encodeURIComponent(jobId)}/cancel`,
          { method: "POST" },
          "couldn't cancel that model move",
        );
      },
      async rollbackMove() {
        return requestJson<{ status: string; move_id: string | null }>(
          "/desktop/model-assets/move/rollback",
          { method: "POST" },
          "couldn't roll back that model move",
        );
      },
    },
    system: {
      async get() {
        return requestJson<JinxSystemHealth>("/system/health", undefined, "local services unavailable");
      },
    },
    connections: {
      mobilePairing: false,
      async list() {
        throw new JinxClientError("mobile pairing is unavailable in the desktop edition", 501);
      },
      async startPairing() {
        throw new JinxClientError("mobile pairing is unavailable in the desktop edition", 501);
      },
      async revoke() {
        throw new JinxClientError("mobile pairing is unavailable in the desktop edition", 501);
      },
    },
    archive: {
      async clear() {
        await request(withQuery("/archive", { user_id: DESKTOP_USER_ID }), { method: "DELETE" }, "couldn't delete the archive");
      },
      async delete(id) {
        await request(
          withQuery(`/archive/${encodeURIComponent(id)}`, { user_id: DESKTOP_USER_ID }),
          { method: "DELETE" },
          "couldn't delete that",
        );
      },
      async list() {
        const payload = await requestJson<ArchiveListResponse>(
          withQuery("/archive", { user_id: DESKTOP_USER_ID }),
          undefined,
          "couldn't load your archive",
        );
        return payload.generations ?? [];
      },
      async readArtifact(id) {
        return requestBlob(
          withQuery(`/archive/${encodeURIComponent(id)}/file`, { user_id: DESKTOP_USER_ID }),
          undefined,
          "couldn't load that image",
        );
      },
      async runOperation({ name, inputArtifactId, model }) {
        const started = await requestJson<OperationStartResponse>(
          `/operations/${encodeURIComponent(name)}`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              user_id: DESKTOP_USER_ID,
              input_artifact_id: inputArtifactId,
              ...(model ? { model } : {}),
            }),
          },
          "couldn't start that",
        );
        const statusPath = OPERATION_STATUS_PATH[name];

        for (;;) {
          await sleep(OPERATION_POLL_INTERVAL_MS);
          const status = await requestJson<JobStatusResponse>(
            withQuery(`/${statusPath}/status/${encodeURIComponent(started.job_id)}`, { user_id: DESKTOP_USER_ID }),
            undefined,
            "couldn't check status",
          );
          if (status.status === "done") return;
          if (["error", "cancelled", "interrupted"].includes(status.status)) {
            throw new JinxClientError(
              redactSecret(status.error ?? `${name} didn't finish (${status.status})`, accessToken),
              null,
            );
          }
        }
      },
    },
    storage: {
      async get() {
        return requestJson<JinxStorageStatus>("/desktop/storage", undefined, "couldn't read Library storage");
      },
      async validate(path: string) {
        return requestJson<JinxLibraryValidation>(
          "/desktop/storage/validate",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ path }),
          },
          "couldn't validate that Library folder",
        );
      },
      async move(targetRoot: string) {
        return requestJson<{ job_id: string }>(
          "/desktop/storage/move",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ target_root: targetRoot }),
          },
          "couldn't move the Jinx Library",
        );
      },
      async resume(targetRoot: string) {
        return requestJson<{ job_id: string }>(
          "/desktop/storage/move/resume",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ target_root: targetRoot }),
          },
          "couldn't resume the Jinx Library move",
        );
      },
      async getMoveStatus(jobId: string) {
        return requestJson<JinxStorageMoveStatus>(
          `/desktop/storage/move/status/${encodeURIComponent(jobId)}`,
          undefined,
          "couldn't check the Jinx Library move",
        );
      },
      async cancelMove(jobId: string) {
        return requestJson<{ ok: boolean }>(
          `/desktop/storage/move/${encodeURIComponent(jobId)}/cancel`,
          { method: "POST" },
          "couldn't cancel the Jinx Library move",
        );
      },
      async rollbackMove() {
        return requestJson<{ status: string; move_id: string | null }>(
          "/desktop/storage/move/rollback",
          { method: "POST" },
          "couldn't roll back the Jinx Library move",
        );
      },
    },
    chat: {
      async listSessions(query, signal) {
        const path = withQuery("/chat/sessions", {
          user_id: DESKTOP_USER_ID,
          q: query?.trim() ? query.trim().slice(0, 120) : undefined,
        });
        return requestJson<{ sessions: ChatSession[] }>(path, signal ? { signal } : undefined, "couldn't load your chats");
      },
      async getSession(id, signal) {
        return requestJson<ChatSessionDetail>(
          withQuery(`/chat/sessions/${encodeURIComponent(id)}/messages`, { user_id: DESKTOP_USER_ID }),
          signal ? { signal } : undefined,
          "couldn't load that chat",
        );
      },
      async createSession(input = {}) {
        return requestJson<ChatSessionCreateResult>(
          "/chat/sessions",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              user_id: DESKTOP_USER_ID,
              ...(input.model !== undefined ? { model: input.model } : {}),
              ...(input.workflow !== undefined ? { workflow: input.workflow } : {}),
              ...(input.internetEnabled !== undefined ? { internet_enabled: input.internetEnabled } : {}),
              ...(input.characterId !== undefined ? { character_id: input.characterId } : {}),
            }),
          },
          "couldn't start a new chat",
        );
      },
      async updateSession(id, update: ChatSessionUpdate) {
        return requestJson<ChatSession>(
          `/chat/sessions/${encodeURIComponent(id)}`,
          {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              user_id: DESKTOP_USER_ID,
              ...(update.model !== undefined ? { model: update.model } : {}),
              ...(update.title !== undefined ? { title: update.title } : {}),
              ...(update.pinned !== undefined ? { pinned: update.pinned } : {}),
              ...(update.workflow !== undefined ? { workflow: update.workflow } : {}),
              ...(update.internetEnabled !== undefined
                ? { internet_enabled: update.internetEnabled, update_internet: true }
                : {}),
              ...(update.characterId !== undefined
                ? { character_id: update.characterId, update_character: true }
                : {}),
              ...(update.temperature !== undefined ? { temperature: update.temperature } : {}),
              ...(update.maxOutputTokens !== undefined ? { max_output_tokens: update.maxOutputTokens } : {}),
            }),
          },
          "couldn't update that conversation",
        );
      },
      async deleteSession(id) {
        await request(
          withQuery(`/chat/sessions/${encodeURIComponent(id)}`, { user_id: DESKTOP_USER_ID }),
          { method: "DELETE" },
          "couldn't delete that chat",
        );
      },
      async branchSession(id, messageIndex) {
        return requestJson<ChatSession>(
          `/chat/sessions/${encodeURIComponent(id)}/branch`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              user_id: DESKTOP_USER_ID,
              ...(messageIndex !== undefined ? { message_index: messageIndex } : {}),
            }),
          },
          "couldn't branch this chat",
        );
      },
      async streamMessage(input: ChatStreamInput, handlers: ChatStreamHandlers = {}, signal?: AbortSignal) {
        const options = input.options ?? {};
        const body: Record<string, unknown> = {
          user_id: DESKTOP_USER_ID,
          session_id: input.sessionId,
          message: input.message.trim(),
        };
        if (input.context !== undefined) body.context = input.context.slice(0, 8000);
        if (options.allowImageGeneration !== undefined) body.allow_image_generation = options.allowImageGeneration;
        if (options.imageModel) body.image_model = options.imageModel;
        if (options.videoModel) body.video_model = options.videoModel;
        if (options.imageMode && options.imageMode !== "auto") body.image_mode = options.imageMode;
        if (options.attachments?.length) body.attachments = options.attachments.map(mapChatAttachment);

        const response = await request(
          "/chat/stream",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
            ...(signal ? { signal } : {}),
          },
          "chat backend unreachable, try again in a sec",
        );
        if (!response.body) throw new JinxClientError("chat stream was unavailable", null);
        try {
          return await consumeChatStream(response.body, handlers);
        } catch (cause) {
          if (cause instanceof Error && cause.name === "AbortError") rethrowAbort(cause, accessToken);
          const status = cause instanceof JinxClientError ? cause.status : null;
          const message = cause instanceof Error ? cause.message : "chat stream failed";
          throw new JinxClientError(redactSecret(message, accessToken), status);
        }
      },
      async generateScene(sessionId, imageModel) {
        return requestJson<ChatReply>(
          "/chat/scene",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              user_id: DESKTOP_USER_ID,
              session_id: sessionId,
              ...(imageModel ? { image_model: imageModel } : {}),
            }),
          },
          "the local image model could not render this scene",
        );
      },
      async importContext(input: CharacterImportContextInput) {
        return requestJson<CharacterImportContextResult>(
          "/characters/import-context",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ user_id: DESKTOP_USER_ID, ...input }),
          },
          "couldn't import saved Context",
        );
      },
      async readCharacterAvatar(characterId) {
        return requestBlob(
          withQuery(`/characters/${encodeURIComponent(characterId)}/avatar`, { user_id: DESKTOP_USER_ID }),
          undefined,
          "profile picture not found",
        );
      },
      async getCharacters(includeArchived = false) {
        return requestJson<{ characters: JinxCharacterInfo[]; default_character_id: string | null }>(
          withQuery("/characters", { user_id: DESKTOP_USER_ID, include_archived: includeArchived }),
          undefined,
          "character service is unavailable",
        );
      },
    },
    image: {
      async startGeneration(input) {
        const payload = await requestJson<unknown>(
          "/image",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              user_id: DESKTOP_USER_ID,
              prompt: input.prompt,
              model: input.model,
              ...(input.width !== undefined ? { width: input.width } : {}),
              ...(input.height !== undefined ? { height: input.height } : {}),
              ...(input.enhance !== undefined ? { enhance: input.enhance } : {}),
              ...(input.negativePrompt !== undefined ? { negative_prompt: input.negativePrompt } : {}),
              ...(input.loras !== undefined
                ? {
                    loras: input.loras.map((lora) => ({
                      id: lora.id,
                      strength: lora.strength,
                      ...(lora.region ? { region: lora.region } : {}),
                    })),
                  }
                : {}),
            }),
          },
          "couldn't start generation",
        );
        return parseImageJob(payload);
      },
      async getStatus(jobId, signal) {
        const payload = await requestJson<unknown>(
          withQuery(`/image/status/${encodeURIComponent(jobId)}`, { user_id: DESKTOP_USER_ID }),
          signal ? { signal } : undefined,
          "couldn't check status",
        );
        return parseImageJobStatus(payload);
      },
      async readResult(jobId, signal) {
        return requestBlob(
          withQuery(`/image/result/${encodeURIComponent(jobId)}`, { user_id: DESKTOP_USER_ID }),
          signal ? { signal } : undefined,
          "couldn't load the generated image",
        );
      },
      async cancel(jobId) {
        return requestJson<{ ok: boolean }>(
          withQuery(`/jobs/${encodeURIComponent(jobId)}/cancel`, { user_id: DESKTOP_USER_ID }),
          { method: "POST" },
          "couldn't cancel generation",
        );
      },
      async listModels() {
        return requestJson<{ models: JinxModelInfo[] }>("/image", undefined, "couldn't load installed image models");
      },
      async listLoras() {
        return requestJson<JinxImageLoraList>("/image/loras", undefined, "couldn't load image LoRAs");
      },
    },
    modelDownloads: {
      async start(kind: JinxModelKind, key: string) {
        return requestJson<{ job_id: string }>(
          "/models/download",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ kind, key, user_id: DESKTOP_USER_ID }),
          },
          "couldn't start download",
        );
      },
      async getStatus(jobId: string) {
        const payload = await requestJson<unknown>(
          withQuery(`/models/download/status/${encodeURIComponent(jobId)}`, { user_id: DESKTOP_USER_ID }),
          undefined,
          "couldn't check download status",
        );
        return parseModelDownloadStatus(payload);
      },
    },
    downloads: {
      async list() {
        const payload = await requestJson<unknown>("/jobs/queue?user_id=local", undefined, "couldn't load downloads");
        return parseDownloadQueue(payload);
      },
      async pause(jobId: string) {
        return requestJson<{ ok: boolean; status: string }>(
          `/jobs/${encodeURIComponent(jobId)}/pause?user_id=local`,
          { method: "POST" },
          "couldn't pause that download",
        );
      },
      async resume(jobId: string) {
        return requestJson<{ ok: boolean; status: string }>(
          `/jobs/${encodeURIComponent(jobId)}/resume?user_id=local`,
          { method: "POST" },
          "couldn't resume that download",
        );
      },
      async cancel(jobId: string) {
        return requestJson<{ ok: boolean }>(
          `/jobs/${encodeURIComponent(jobId)}/cancel?user_id=local`,
          { method: "POST" },
          "couldn't cancel that download",
        );
      },
      async retry(jobId: string) {
        return requestJson<{ ok: boolean; status: string }>(
          `/jobs/${encodeURIComponent(jobId)}/retry?user_id=local`,
          { method: "POST" },
          "couldn't retry that download",
        );
      },
      async remove(jobId: string) {
        return requestJson<{ ok: boolean; status: string }>(
          `/jobs/${encodeURIComponent(jobId)}?user_id=local`,
          { method: "DELETE" },
          "couldn't remove that download",
        );
      },
    },
    diagnostics: {
      async get() {
        return requestJson<DiagnosticsSnapshot>("/diagnostics", undefined, "couldn't read local diagnostics");
      },
      async createSupportBundle() {
        return requestBlob("/diagnostics/support-bundle", { method: "POST" }, "couldn't create a support bundle");
      },
    },
    backup: {
      async export(includeMedia = false) {
        return requestBlob(
          "/backup/export",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ include_media: includeMedia }),
          },
          "couldn't export a Jinx backup",
        );
      },
      async inspect(file: Blob, filename = "jinx-backup.zip") {
        return requestUpload<BackupReview>("/backup/inspect", file, filename, "couldn't inspect that backup");
      },
      async import(file: Blob, filename = "jinx-backup.zip") {
        return requestUpload<BackupImportResult>("/backup/import", file, filename, "couldn't import that backup");
      },
    },
    modelCatalog: {
      async get() {
        const payload = await requestJson<unknown>(
          "/desktop/model-catalog",
          undefined,
          "couldn't read the signed model catalog",
        );
        return parseModelCatalogSnapshot(payload);
      },
      async refresh() {
        const payload = await requestJson<unknown>(
          "/desktop/model-catalog/refresh",
          { method: "POST" },
          "couldn't refresh the signed model catalog",
        );
        return parseModelCatalogSnapshot(payload);
      },
      async accept(key: string) {
        return requestJson<ModelCatalogAcceptance>(
          `/desktop/model-catalog/entries/${encodeURIComponent(key)}/accept`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ accepted: true }),
          },
          "couldn't record model terms acceptance",
        );
      },
      async startDownload(key: string) {
        return requestJson<{ job_id: string }>(
          "/desktop/model-catalog/download",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ key }),
          },
          "couldn't start the catalog download",
        );
      },
      async getDownloadStatus(jobId: string) {
        const payload = await requestJson<unknown>(
          `/desktop/model-catalog/download/status/${encodeURIComponent(jobId)}`,
          undefined,
          "couldn't check catalog download status",
        );
        return parseModelCatalogDownloadStatus(payload);
      },
      async cancelDownload(jobId: string) {
        return requestJson<{ ok: boolean }>(
          `/desktop/model-catalog/download/${encodeURIComponent(jobId)}/cancel`,
          { method: "POST" },
          "couldn't cancel the catalog download",
        );
      },
    },
  };
}
