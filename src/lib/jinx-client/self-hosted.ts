import { JinxClientError } from "./errors";
import type { ArchiveOperationName, JinxClient } from "./port";
import {
  DESKTOP_HANDSHAKE_CONTRACT_VERSION,
  type ArchiveGeneration,
  type BackupImportResult,
  type BackupReview,
  type DesktopCapabilityName,
  type DesktopCapabilityStatus,
  type DesktopComponentName,
  type DesktopComponentStatus,
  type DesktopHandshake,
  type ModelCatalogAcceptance,
  type ModelCatalogDownloadStatus,
  type ModelCatalogEntryAction,
  type ModelCatalogEntryStatus,
  type ModelCatalogSnapshot,
  type ModelCatalogStatus,
  type DiagnosticsSnapshot,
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

  return {
    async handshake() {
      const payload = await requestJson<unknown>(
        "/api/desktop/handshake",
        undefined,
        "couldn't read the local startup handshake",
      );
      return parseDesktopHandshake(payload);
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
