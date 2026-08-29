import { JinxClientError } from "./errors";
import { consumeChatStream } from "./chat-stream";
import { createUnavailableCredentialPort } from "./credentials";
import type { ArchiveOperationName, JinxClient } from "./port";
import { fromSettingsWire, toSettingsWire, type SettingsWireResponse } from "./settings-contract";
import {
  type CharacterImportContextInput,
  type CharacterImportContextResult,
  type ChatReply,
  type ChatSession,
  type ChatSessionCreateResult,
  type ChatSessionDetail,
  type ChatSessionUpdate,
  type ChatStreamHandlers,
  type ChatStreamInput,
  DESKTOP_HANDSHAKE_CONTRACT_VERSION,
  type ArchiveGeneration,
  type BackupImportResult,
  type BackupReview,
  type DesktopCapabilityName,
  type DesktopCapabilityStatus,
  type DesktopComponentName,
  type DesktopComponentStatus,
  type DesktopHandshake,
  type JinxDownloadQueueSnapshot,
  type ModelCatalogAcceptance,
  type ModelCatalogDownloadStatus,
  type ModelCatalogEntryAction,
  type ModelCatalogEntryStatus,
  type ModelCatalogSnapshot,
  type ModelCatalogStatus,
  type DiagnosticsSnapshot,
  type JinxCharacterInfo,
  type JinxCharacterInput,
  type JinxCharacterNote,
  type JinxDeviceInfo,
  type JinxImageJob,
  type JinxImageLoraInfo,
  type JinxImageJobStatus,
  type JinxImageLoraList,
  type JinxModelAsset,
  type JinxModelAssetImportResult,
  type JinxModelAssetKind,
  type JinxModelAssetMoveStatus,
  type JinxModelAssetRemovalPreview,
  type JinxLibraryValidation,
  type JinxModelDownloadStatus,
  type JinxModelKind,
  type JinxModelInfo,
  type JinxSettingsUpdate,
  type JinxSystemHealth,
  type JinxStorageMoveStatus,
  type JinxStorageStatus,
} from "./types";

type Fetcher = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>;

interface SelfHostedClientDependencies {
  fetcher?: Fetcher;
  sleep?: (delayMs: number) => Promise<void>;
}

interface ArchiveListResponse {
  generations?: ArchiveGeneration[];
}

interface OperationStartResponse {
  job_id: string;
}

interface JobStatusResponse {
  status: string;
  error?: string | null;
}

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

const OPERATION_STATUS_PATH: Record<ArchiveOperationName, "image" | "video"> = {
  upscale_image: "image",
  image_to_video: "video",
};

const OPERATION_POLL_INTERVAL_MS = 2000;

export function createSelfHostedJinxClient({
  fetcher = globalThis.fetch,
  sleep = (delayMs) => new Promise((resolve) => setTimeout(resolve, delayMs)),
}: SelfHostedClientDependencies = {}): JinxClient {
  async function request(
    path: string,
    init?: RequestInit,
    fallback = "local Jinx request failed",
  ): Promise<Response> {
    let response: Response;
    try {
      response = await fetcher(path, init);
    } catch (cause) {
      if (cause instanceof Error && cause.name === "AbortError") throw cause;
      const message = cause instanceof Error ? cause.message : "local Jinx request failed";
      throw new JinxClientError(message, null);
    }
    if (!response.ok) {
      const payload = (await response.json().catch(() => null)) as { error?: unknown } | null;
      const message = typeof payload?.error === "string" ? payload.error : fallback;
      throw new JinxClientError(message, response.status);
    }
    return response;
  }

  async function requestJson<T>(path: string, init?: RequestInit, fallback?: string): Promise<T> {
    const response = await request(path, init, fallback);
    try {
      return (await response.json()) as T;
    } catch {
      throw new JinxClientError(fallback ?? "local Jinx returned invalid JSON", response.status);
    }
  }

  async function requestBackupFile<T>(path: string, file: Blob, filename: string, fallback: string): Promise<T> {
    const form = new FormData();
    form.append("file", file, filename);
    return requestJson<T>(path, { method: "POST", body: form }, fallback);
  }

  function parseDesktopHandshake(payload: unknown): DesktopHandshake {
    if (!payload || typeof payload !== "object") {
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

  return {
    async handshake() {
      const payload = await requestJson<unknown>(
        "/api/desktop/handshake",
        undefined,
        "couldn't read the local startup handshake",
      );
      return parseDesktopHandshake(payload);
    },
    settings: {
      capabilities: {
        mobilePairing: true,
        credentialStore: "self-hosted",
        mcpCredentialStore: "self-hosted",
      },
      credentials: createUnavailableCredentialPort("self-hosted settings keep credentials in local settings"),
      async get() {
        const payload = await requestJson<SettingsWireResponse>("/api/settings", undefined, "couldn't load settings");
        return fromSettingsWire(payload);
      },
      async update(input: JinxSettingsUpdate) {
        const payload = await requestJson<SettingsWireResponse>(
          "/api/settings",
          {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(toSettingsWire(input)),
          },
          "couldn't save settings",
        );
        return fromSettingsWire(payload);
      },
    },
    characters: {
      async list(includeArchived = false) {
        const query = includeArchived ? "?includeArchived=true" : "";
        return requestJson<{ characters: JinxCharacterInfo[]; default_character_id: string | null }>(
          `/api/characters${query}`,
          undefined,
          "character service is unavailable",
        );
      },
      async create(input: JinxCharacterInput) {
        return requestJson<JinxCharacterInfo>(
          "/api/characters",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(input),
          },
          "character service is unavailable",
        );
      },
      async update(id: string, input: Partial<JinxCharacterInput>) {
        return requestJson<JinxCharacterInfo>(
          `/api/characters/${encodeURIComponent(id)}`,
          {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(input),
          },
          "character service is unavailable",
        );
      },
      async setDefault(id: string | null) {
        return requestJson<{ character_id: string | null }>(
          "/api/characters/default",
          {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ characterId: id }),
          },
          "couldn't update the default character",
        );
      },
      async listNotes(id: string) {
        return requestJson<{ notes: JinxCharacterNote[] }>(
          `/api/characters/${encodeURIComponent(id)}/notes`,
          undefined,
          "couldn't load character notes",
        );
      },
      async createNote(id: string, input) {
        return requestJson<JinxCharacterNote>(
          `/api/characters/${encodeURIComponent(id)}/notes`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(input),
          },
          "couldn't save character note",
        );
      },
      async updateNote(id: string, noteId: string, input) {
        return requestJson<JinxCharacterNote>(
          `/api/characters/${encodeURIComponent(id)}/notes/${encodeURIComponent(noteId)}`,
          {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(input),
          },
          "couldn't save character note",
        );
      },
      async deleteNote(id: string, noteId: string) {
        return requestJson<{ ok: boolean }>(
          `/api/characters/${encodeURIComponent(id)}/notes/${encodeURIComponent(noteId)}`,
          { method: "DELETE" },
          "couldn't delete character note",
        );
      },
      async archive(id: string) {
        return requestJson<JinxCharacterInfo>(
          `/api/characters/${encodeURIComponent(id)}/archive`,
          { method: "POST" },
          "couldn't archive character",
        );
      },
      async restore(id: string) {
        return requestJson<JinxCharacterInfo>(
          `/api/characters/${encodeURIComponent(id)}/restore`,
          { method: "POST" },
          "couldn't restore character",
        );
      },
      async delete(id: string) {
        return requestJson<{ ok: boolean }>(
          `/api/characters/${encodeURIComponent(id)}`,
          { method: "DELETE" },
          "couldn't delete character",
        );
      },
      async importContext(input) {
        return requestJson<CharacterImportContextResult>(
          "/api/characters/import-context",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(input),
          },
          "couldn't import saved Context",
        );
      },
      async readAvatar(id: string, updatedAt?: string | null) {
        const query = updatedAt ? `?v=${encodeURIComponent(updatedAt)}` : "";
        const response = await request(
          `/api/characters/${encodeURIComponent(id)}/avatar${query}`,
          undefined,
          "profile picture not found",
        );
        return response.blob();
      },
      async updateAvatar(id: string, data: Blob, contentType: string) {
        return requestJson<JinxCharacterInfo>(
          `/api/characters/${encodeURIComponent(id)}/avatar`,
          { method: "PUT", headers: { "Content-Type": contentType }, body: data },
          "couldn't update profile picture",
        );
      },
      async deleteAvatar(id: string) {
        return requestJson<JinxCharacterInfo>(
          `/api/characters/${encodeURIComponent(id)}/avatar`,
          { method: "DELETE" },
          "couldn't remove profile picture",
        );
      },
    },
    loras: {
      async list() {
        return requestJson<JinxImageLoraList>("/api/loras", undefined, "couldn't load image LoRAs");
      },
      async update(id, input) {
        return requestJson<JinxImageLoraInfo>(
          "/api/loras",
          {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id, ...input }),
          },
          "couldn't update LoRA metadata",
        );
      },
    },
    modelAssets: {
      async list(kind?: JinxModelAssetKind) {
        const query = kind ? `?kind=${encodeURIComponent(kind)}` : "";
        return requestJson<{ assets: JinxModelAsset[] }>(
          `/api/model-assets${query}`,
          undefined,
          "couldn't load Model Library assets",
        );
      },
      async importFolder(path: string, kind: JinxModelAssetKind) {
        return requestJson<JinxModelAssetImportResult>(
          "/api/model-assets",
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
          `/api/model-assets/${encodeURIComponent(id)}/removal-preview`,
          undefined,
          "couldn't inspect model removal",
        );
      },
      async remove(id: string, options = {}) {
        return requestJson<{ ok: boolean; asset_id: string; files_deleted: boolean }>(
          `/api/model-assets/${encodeURIComponent(id)}`,
          {
            method: "DELETE",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ confirm: options.confirm === true, delete_files: options.deleteFiles === true }),
          },
          "couldn't remove that model asset",
        );
      },
      async move(id: string, targetRoot: string) {
        return requestJson<{ job_id: string }>(
          `/api/model-assets/${encodeURIComponent(id)}/move`,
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
          `/api/model-assets/move/${encodeURIComponent(jobId)}/resume`,
          { method: "POST" },
          "couldn't resume that model move",
        );
      },
      async getMoveStatus(jobId: string) {
        return requestJson<JinxModelAssetMoveStatus>(
          `/api/model-assets/move/status/${encodeURIComponent(jobId)}`,
          undefined,
          "couldn't check that model move",
        );
      },
      async cancelMove(jobId: string) {
        return requestJson<{ ok: boolean }>(
          `/api/model-assets/move/${encodeURIComponent(jobId)}/cancel`,
          { method: "POST" },
          "couldn't cancel that model move",
        );
      },
      async rollbackMove() {
        return requestJson<{ status: string; move_id: string | null }>(
          "/api/model-assets/move/rollback",
          { method: "POST" },
          "couldn't roll back that model move",
        );
      },
    },
    system: {
      async get() {
        return requestJson<JinxSystemHealth>("/api/system/health/web", undefined, "local services unavailable");
      },
    },
    connections: {
      mobilePairing: true,
      async list() {
        return requestJson<{ devices: JinxDeviceInfo[] }>("/api/devices", undefined, "couldn't load devices");
      },
      async startPairing(network = "lan") {
        return requestJson("/api/pairing/start", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ network }),
        }, "couldn't start pairing");
      },
      async revoke(id: string) {
        return requestJson<{ ok: boolean }>(
          `/api/devices/${encodeURIComponent(id)}`,
          { method: "DELETE" },
          "couldn't revoke device",
        );
      },
    },
    archive: {
      async clear() {
        await request("/api/archive", { method: "DELETE" }, "couldn't delete the archive");
      },
      async delete(id) {
        await request(`/api/archive/${encodeURIComponent(id)}`, { method: "DELETE" }, "couldn't delete that");
      },
      async list() {
        const payload = await requestJson<ArchiveListResponse>("/api/archive", undefined, "couldn't load your archive");
        return payload.generations ?? [];
      },
      async readArtifact(id) {
        const response = await request(
          `/api/archive/${encodeURIComponent(id)}/file`,
          undefined,
          "couldn't load that image",
        );
        return response.blob();
      },
      async runOperation({ name, inputArtifactId, model }) {
        const started = await requestJson<OperationStartResponse>(
          `/api/operations/${name}`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ inputArtifactId, ...(model ? { model } : {}) }),
          },
          "couldn't start that",
        );
        const statusPath = OPERATION_STATUS_PATH[name];

        for (;;) {
          await sleep(OPERATION_POLL_INTERVAL_MS);
          const status = await requestJson<JobStatusResponse>(
            `/api/${statusPath}/status/${started.job_id}`,
            undefined,
            "couldn't check status",
          );
          if (status.status === "done") return;
          if (["error", "cancelled", "interrupted"].includes(status.status)) {
            throw new JinxClientError(status.error ?? `${name} didn't finish (${status.status})`, null);
          }
        }
      },
    },
    storage: {
      async get() {
        return requestJson<JinxStorageStatus>("/api/desktop/storage", undefined, "couldn't read Library storage");
      },
      async validate(path: string) {
        return requestJson<JinxLibraryValidation>(
          "/api/desktop/storage/validate",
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
          "/api/desktop/storage/move",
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
          "/api/desktop/storage/move/resume",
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
          `/api/desktop/storage/move/status/${encodeURIComponent(jobId)}`,
          undefined,
          "couldn't check the Jinx Library move",
        );
      },
      async cancelMove(jobId: string) {
        return requestJson<{ ok: boolean }>(
          `/api/desktop/storage/move/${encodeURIComponent(jobId)}/cancel`,
          { method: "POST" },
          "couldn't cancel the Jinx Library move",
        );
      },
      async rollbackMove() {
        return requestJson<{ status: string; move_id: string | null }>(
          "/api/desktop/storage/move/rollback",
          { method: "POST" },
          "couldn't roll back the Jinx Library move",
        );
      },
    },
    chat: {
      async listSessions(query, signal) {
        const params = query?.trim() ? `?q=${encodeURIComponent(query.trim().slice(0, 120))}` : "";
        return requestJson<{ sessions: ChatSession[] }>(
          `/api/chat/sessions${params}`,
          signal ? { signal } : undefined,
          "couldn't load your chats",
        );
      },
      async getSession(id, signal) {
        return requestJson<ChatSessionDetail>(
          `/api/chat/sessions/${encodeURIComponent(id)}`,
          signal ? { signal } : undefined,
          "couldn't load that chat",
        );
      },
      async createSession(input = {}) {
        return requestJson<ChatSessionCreateResult>(
          "/api/chat/sessions",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(input),
          },
          "couldn't start a new chat",
        );
      },
      async updateSession(id, update: ChatSessionUpdate) {
        return requestJson<ChatSession>(
          `/api/chat/sessions/${encodeURIComponent(id)}`,
          {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(update),
          },
          "couldn't update that conversation",
        );
      },
      async deleteSession(id) {
        await request(
          `/api/chat/sessions/${encodeURIComponent(id)}`,
          { method: "DELETE" },
          "couldn't delete that chat",
        );
      },
      async branchSession(id, messageIndex) {
        return requestJson<ChatSession>(
          `/api/chat/sessions/${encodeURIComponent(id)}`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(messageIndex === undefined ? {} : { message_index: messageIndex }),
          },
          "couldn't branch this chat",
        );
      },
      async streamMessage(input: ChatStreamInput, handlers: ChatStreamHandlers = {}, signal?: AbortSignal) {
        const options = input.options ?? {};
        const response = await request(
          "/api/chat/stream",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              message: input.message,
              sessionId: input.sessionId,
              ...(input.context ? { context: input.context } : {}),
              ...(options.allowImageGeneration ? { allowImageGeneration: true } : {}),
              ...(options.imageModel ? { imageModel: options.imageModel } : {}),
              ...(options.videoModel ? { videoModel: options.videoModel } : {}),
              ...(options.imageMode && options.imageMode !== "auto" ? { imageMode: options.imageMode } : {}),
              ...(options.attachments?.length ? { attachments: options.attachments } : {}),
            }),
            ...(signal ? { signal } : {}),
          },
          "chat backend unreachable, try again in a sec",
        );
        if (!response.body) throw new JinxClientError("chat stream was unavailable", null);
        return consumeChatStream(response.body, handlers);
      },
      async generateScene(sessionId, imageModel) {
        return requestJson<ChatReply>(
          "/api/chat/scene",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ sessionId, ...(imageModel ? { imageModel } : {}) }),
          },
          "the local image model could not render this scene",
        );
      },
      async importContext(input: CharacterImportContextInput) {
        return requestJson<CharacterImportContextResult>(
          "/api/characters/import-context",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(input),
          },
          "couldn't import saved Context",
        );
      },
      async readCharacterAvatar(characterId, updatedAt) {
        const query = updatedAt ? `?v=${encodeURIComponent(updatedAt)}` : "";
        const response = await request(
          `/api/characters/${encodeURIComponent(characterId)}/avatar${query}`,
          undefined,
          "profile picture not found",
        );
        return response.blob();
      },
      async getCharacters(includeArchived = false) {
        const query = includeArchived ? "?includeArchived=true" : "";
        return requestJson<{ characters: JinxCharacterInfo[]; default_character_id: string | null }>(
          `/api/characters${query}`,
          undefined,
          "character service is unavailable",
        );
      },
    },
    image: {
      async startGeneration(input) {
        const payload = await requestJson<unknown>(
          "/api/image",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(input),
          },
          "couldn't start generation",
        );
        return parseImageJob(payload);
      },
      async getStatus(jobId, signal) {
        const payload = await requestJson<unknown>(
          `/api/image/status/${encodeURIComponent(jobId)}`,
          signal ? { signal } : undefined,
          "couldn't check status",
        );
        return parseImageJobStatus(payload);
      },
      async readResult(jobId, signal) {
        const response = await request(
          `/api/image/result/${encodeURIComponent(jobId)}`,
          signal ? { signal } : undefined,
          "couldn't load the generated image",
        );
        return response.blob();
      },
      async cancel(jobId) {
        return requestJson<{ ok: boolean }>(
          `/api/jobs/${encodeURIComponent(jobId)}/cancel`,
          { method: "POST" },
          "couldn't cancel generation",
        );
      },
      async listModels() {
        return requestJson<{ models: JinxModelInfo[] }>(
          "/api/models/image",
          undefined,
          "couldn't load installed image models",
        );
      },
      async listLoras() {
        return requestJson<JinxImageLoraList>("/api/loras", undefined, "couldn't load image LoRAs");
      },
    },
    modelDownloads: {
      async start(kind: JinxModelKind, key: string) {
        return requestJson<{ job_id: string }>(
          "/api/models/download",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ kind, key }),
          },
          "couldn't start download",
        );
      },
      async getStatus(jobId: string) {
        const payload = await requestJson<unknown>(
          `/api/models/download/status/${encodeURIComponent(jobId)}`,
          undefined,
          "couldn't check download status",
        );
        return parseModelDownloadStatus(payload);
      },
    },
    downloads: {
      async list() {
        const payload = await requestJson<unknown>("/api/jobs/queue", undefined, "couldn't load downloads");
        return parseDownloadQueue(payload);
      },
      async pause(jobId: string) {
        return requestJson<{ ok: boolean; status: string }>(
          `/api/jobs/${encodeURIComponent(jobId)}/pause`,
          { method: "POST" },
          "couldn't pause that download",
        );
      },
      async resume(jobId: string) {
        return requestJson<{ ok: boolean; status: string }>(
          `/api/jobs/${encodeURIComponent(jobId)}/resume`,
          { method: "POST" },
          "couldn't resume that download",
        );
      },
      async cancel(jobId: string) {
        return requestJson<{ ok: boolean }>(
          `/api/jobs/${encodeURIComponent(jobId)}/cancel`,
          { method: "POST" },
          "couldn't cancel that download",
        );
      },
      async retry(jobId: string) {
        return requestJson<{ ok: boolean; status: string }>(
          `/api/jobs/${encodeURIComponent(jobId)}/retry`,
          { method: "POST" },
          "couldn't retry that download",
        );
      },
      async remove(jobId: string) {
        return requestJson<{ ok: boolean; status: string }>(
          `/api/jobs/${encodeURIComponent(jobId)}`,
          { method: "DELETE" },
          "couldn't remove that download",
        );
      },
    },
    diagnostics: {
      async get() {
        return requestJson<DiagnosticsSnapshot>(
          "/api/desktop/diagnostics",
          undefined,
          "couldn't read local diagnostics",
        );
      },
      async createSupportBundle() {
        const response = await request(
          "/api/desktop/diagnostics/support-bundle",
          { method: "POST" },
          "couldn't create a support bundle",
        );
        return response.blob();
      },
    },
    backup: {
      async export(includeMedia = false) {
        const response = await request(
          "/api/desktop/backup/export",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ include_media: includeMedia }),
          },
          "couldn't export a Jinx backup",
        );
        return response.blob();
      },
      async inspect(file, filename = "jinx-backup.zip") {
        return requestBackupFile<BackupReview>(
          "/api/desktop/backup/inspect",
          file,
          filename,
          "couldn't inspect that backup",
        );
      },
      async import(file, filename = "jinx-backup.zip") {
        return requestBackupFile<BackupImportResult>(
          "/api/desktop/backup/import",
          file,
          filename,
          "couldn't import that backup",
        );
      },
    },
    modelCatalog: {
      async get() {
        const payload = await requestJson<unknown>(
          "/api/desktop/model-catalog",
          undefined,
          "couldn't read the signed model catalog",
        );
        return parseModelCatalogSnapshot(payload);
      },
      async refresh() {
        const payload = await requestJson<unknown>(
          "/api/desktop/model-catalog/refresh",
          { method: "POST" },
          "couldn't refresh the signed model catalog",
        );
        return parseModelCatalogSnapshot(payload);
      },
      async accept(key: string) {
        return requestJson<ModelCatalogAcceptance>(
          `/api/desktop/model-catalog/entries/${encodeURIComponent(key)}/accept`,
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
          "/api/desktop/model-catalog/download",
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
          `/api/desktop/model-catalog/download/status/${encodeURIComponent(jobId)}`,
          undefined,
          "couldn't check catalog download status",
        );
        return parseModelCatalogDownloadStatus(payload);
      },
      async cancelDownload(jobId: string) {
        return requestJson<{ ok: boolean }>(
          `/api/desktop/model-catalog/download/${encodeURIComponent(jobId)}/cancel`,
          { method: "POST" },
          "couldn't cancel the catalog download",
        );
      },
    },
  };
}
