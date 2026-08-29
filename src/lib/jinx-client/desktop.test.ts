import { describe, expect, it, vi } from "vitest";

import { createDesktopJinxClient, validateDesktopEndpoint } from "./desktop";

const endpoint = {
  baseUrl: "http://127.0.0.1:8123/",
  accessToken: "launch-secret",
};

const handshake = {
  contract_version: 1,
  api_version: "0.1.0",
  runtime_manifest_version: "desktop-v1",
  components: {
    api: { status: "healthy" },
    ollama: { status: "healthy" },
    comfyui: { status: "degraded", detail: "warming up" },
  },
  capabilities: {
    chat: { status: "supported" },
    image: { status: "limited", reason: "runtime warming up" },
    video: { status: "unavailable", reason: "not included" },
  },
};

describe("desktop Jinx client", () => {
  it("accepts only loopback HTTP(S) endpoints and never needs the token in the URL", () => {
    expect(validateDesktopEndpoint({ baseUrl: "http://127.0.0.1:8123/" })).toBe("http://127.0.0.1:8123");
    expect(validateDesktopEndpoint({ baseUrl: "https://[::1]:8123" })).toBe("https://[::1]:8123");
    expect(() => validateDesktopEndpoint({ baseUrl: "file:///tmp/jinx" })).toThrow("HTTP or HTTPS");
    expect(() => validateDesktopEndpoint({ baseUrl: "http://192.168.1.20:8123" })).toThrow("loopback");
    expect(() => validateDesktopEndpoint({ baseUrl: "http://evil.example:8123" })).toThrow("loopback");
    expect(() => validateDesktopEndpoint({ baseUrl: "http://localhost:8123/?token=launch-secret" })).toThrow(
      "query",
    );
    expect(() => createDesktopJinxClient({ baseUrl: endpoint.baseUrl, accessToken: "" })).toThrow("access token");
  });

  it("injects the launch secret in an auth header and redacts it from failures", async () => {
    const fetcher = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      expect(new Headers(init?.headers).get("X-Internal-Secret")).toBe(endpoint.accessToken);
      return Response.json({ detail: `backend rejected ${endpoint.accessToken}` }, { status: 503 });
    });
    const client = createDesktopJinxClient(endpoint, { fetcher });

    await expect(client.diagnostics.get()).rejects.toMatchObject({
      name: "JinxClientError",
      status: 503,
      message: "backend rejected <redacted>",
    });
    expect(fetcher).toHaveBeenCalledWith("http://127.0.0.1:8123/diagnostics", expect.any(Object));
    await expect(client.diagnostics.get()).rejects.not.toHaveProperty("message", endpoint.accessToken);
  });

  it("uses the versioned handshake and direct FastAPI paths", async () => {
    const fetcher = vi.fn(async () => Response.json(handshake));
    const client = createDesktopJinxClient({ ...endpoint, fetcher });

    await expect(client.handshake()).resolves.toEqual(handshake);
    expect(fetcher).toHaveBeenCalledWith("http://127.0.0.1:8123/desktop/handshake/v1", expect.any(Object));
  });

  it("maps chat inputs to the FastAPI contract while consuming SSE replies", async () => {
    const stream = new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode('data: {"status":"Thinking…"}\n\n'));
        controller.enqueue(new TextEncoder().encode('data: {"token":"hello"}\n\n'));
        controller.enqueue(new TextEncoder().encode('data: {"done":true,"reply":"hello","model":"qwen"}\n\n'));
        controller.close();
      },
    });
    const fetcher = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body));
      expect(body).toEqual({
        user_id: "local",
        session_id: "session/1",
        message: "hello",
        context: "short context",
        allow_image_generation: true,
        image_model: "sdxl",
        attachments: [{ data_base64: "aGVsbG8=", name: "reference.png", mime_type: "image/png" }],
      });
      expect(new Headers(init?.headers).get("X-Internal-Secret")).toBe(endpoint.accessToken);
      return new Response(stream, { headers: { "Content-Type": "text/event-stream" } });
    });
    const client = createDesktopJinxClient(endpoint, { fetcher });
    const statuses: string[] = [];

    await expect(
      client.chat.streamMessage(
        {
          sessionId: "session/1",
          message: " hello ",
          context: "short context",
          options: {
            allowImageGeneration: true,
            imageModel: "sdxl",
            attachments: [{ dataBase64: "aGVsbG8=", name: "reference.png", mimeType: "image/png" }],
          },
        },
        { onStatus: (status) => statuses.push(status) },
      ),
    ).resolves.toMatchObject({ reply: "hello", model: "qwen" });
    expect(statuses).toEqual(["Thinking…"]);
    expect(fetcher).toHaveBeenCalledWith("http://127.0.0.1:8123/chat/stream", expect.any(Object));
  });

  it("reads protected archive blobs and injects the single-user query", async () => {
    const fetcher = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      expect(new Headers(init?.headers).get("X-Internal-Secret")).toBe(endpoint.accessToken);
      return new Response(new Blob(["image-bytes"], { type: "image/png" }));
    });
    const client = createDesktopJinxClient(endpoint, { fetcher });

    const artifact = await client.archive.readArtifact("generation/1");
    await expect(artifact.text()).resolves.toBe("image-bytes");
    expect(fetcher).toHaveBeenCalledWith(
      "http://127.0.0.1:8123/archive/generation%2F1/file?user_id=local",
      expect.any(Object),
    );
  });

  it("uploads selected backup files as multipart without setting a fake boundary", async () => {
    const review = {
      format: "jinx-backup",
      version: 1,
      created_at: "2026-08-29T00:00:00Z",
      schema_version: 15,
      includes_media: false,
      tables: {},
      model_references: [],
      media_files: 0,
      media_bytes: 0,
      missing_media: 0,
      checksums_verified: true,
    };
    const fetcher = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      expect(init?.body).toBeInstanceOf(FormData);
      expect(new Headers(init?.headers).get("Content-Type")).toBeNull();
      expect(new Headers(init?.headers).get("X-Internal-Secret")).toBe(endpoint.accessToken);
      const uploaded = (init?.body as FormData).get("file");
      expect(uploaded).toBeInstanceOf(File);
      expect((uploaded as File).name).toBe("selected.zip");
      return Response.json(review);
    });
    const client = createDesktopJinxClient(endpoint, { fetcher });

    await expect(client.backup.inspect(new Blob(["zip"]), "selected.zip")).resolves.toEqual(review);
    expect(fetcher).toHaveBeenCalledWith("http://127.0.0.1:8123/backup/inspect", expect.any(Object));
  });

  it("maps image, download, and catalog calls to direct FastAPI routes", async () => {
    const catalog = {
      status: "verified",
      catalog_id: "local-catalog",
      catalog_version: "2026.08.0",
      verified_at: "2026-08-29T00:00:00Z",
      entries: [],
      error: null,
    };
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(Response.json({ job_id: "image-job" }))
      .mockResolvedValueOnce(Response.json({ status: "running", progress: 0.5, status_text: "rendering", error: null }))
      .mockResolvedValueOnce(Response.json({ job_id: "download-job" }))
      .mockResolvedValueOnce(Response.json({ status: "queued", progress: null, status_text: "queued", error: null }))
      .mockResolvedValueOnce(Response.json(catalog));
    const client = createDesktopJinxClient(endpoint, { fetcher });

    await expect(client.image.startGeneration({ prompt: "a local scene", model: "sdxl" })).resolves.toEqual({
      job_id: "image-job",
    });
    await expect(client.image.getStatus("image-job")).resolves.toMatchObject({ status: "running" });
    await expect(client.modelDownloads.start("chat", "qwen3:8b")).resolves.toEqual({ job_id: "download-job" });
    await expect(client.modelDownloads.getStatus("download-job")).resolves.toMatchObject({ status: "queued" });
    await expect(client.modelCatalog.get()).resolves.toEqual(catalog);

    expect(fetcher).toHaveBeenNthCalledWith(1, "http://127.0.0.1:8123/image", expect.any(Object));
    expect(fetcher).toHaveBeenNthCalledWith(2, "http://127.0.0.1:8123/image/status/image-job?user_id=local", expect.any(Object));
    expect(fetcher).toHaveBeenNthCalledWith(3, "http://127.0.0.1:8123/models/download", expect.any(Object));
    expect(fetcher).toHaveBeenNthCalledWith(4, "http://127.0.0.1:8123/models/download/status/download-job?user_id=local", expect.any(Object));
    expect(fetcher).toHaveBeenNthCalledWith(5, "http://127.0.0.1:8123/desktop/model-catalog", expect.any(Object));
  });

  it("reads and controls the authenticated unified download queue", async () => {
    const queue = {
      jobs: [{
        id: "download-1",
        kind: "model_download",
        model: "chat:qwen3:8b",
        display_name: "Qwen 3.5 8B",
        source: "Ollama model registry",
        license: null,
        status: "paused",
        progress: 0.4,
        bytes_done: 40,
        bytes_total: 100,
        speed_bps: null,
        eta_seconds: null,
        status_text: "Paused",
        error: null,
        resumable: true,
        can_pause: false,
        can_resume: true,
        can_cancel: true,
        can_retry: false,
        can_remove: false,
        created_at: "2026-08-29T00:00:00Z",
        updated_at: "2026-08-29T00:00:01Z",
      }],
      active_job_count: 0,
      active_transfer_count: 0,
    };
    const fetcher = vi.fn()
      .mockResolvedValueOnce(Response.json(queue))
      .mockResolvedValueOnce(Response.json({ ok: true, status: "queued" }))
      .mockResolvedValueOnce(Response.json({ ok: true }))
      .mockResolvedValueOnce(Response.json({ ok: true, status: "removed" }));
    const client = createDesktopJinxClient(endpoint, { fetcher });

    await expect(client.downloads.list()).resolves.toEqual(queue);
    await expect(client.downloads.resume("download-1")).resolves.toEqual({ ok: true, status: "queued" });
    await expect(client.downloads.cancel("download-1")).resolves.toEqual({ ok: true });
    await expect(client.downloads.remove("download-1")).resolves.toEqual({ ok: true, status: "removed" });

    expect(fetcher).toHaveBeenNthCalledWith(1, "http://127.0.0.1:8123/jobs/queue?user_id=local", expect.any(Object));
    expect(fetcher).toHaveBeenNthCalledWith(2, "http://127.0.0.1:8123/jobs/download-1/resume?user_id=local", expect.any(Object));
    expect(fetcher).toHaveBeenNthCalledWith(3, "http://127.0.0.1:8123/jobs/download-1/cancel?user_id=local", expect.any(Object));
    expect(fetcher).toHaveBeenNthCalledWith(4, "http://127.0.0.1:8123/jobs/download-1?user_id=local", expect.any(Object));
  });
});
