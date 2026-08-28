import { JinxClientError } from "./errors";
import type { ArchiveOperationName, JinxClient } from "./port";
import type { ArchiveGeneration } from "./types";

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
    const payload = (await response.json()) as T;
    return payload;
  }

  return {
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
  };
}
