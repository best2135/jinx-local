import { describe, expect, it, vi } from "vitest";

import { createSelfHostedJinxClient } from "./self-hosted";

describe("self-hosted Jinx client", () => {
  it("reads the versioned desktop startup handshake", async () => {
    const handshake = {
      contract_version: 1,
      api_version: "0.1.0",
      runtime_manifest_version: "self-hosted-v1",
      components: {
        api: { status: "healthy" },
        ollama: { status: "healthy" },
        comfyui: { status: "healthy" },
      },
      capabilities: {
        chat: { status: "supported" },
        image: { status: "supported" },
        video: { status: "supported" },
      },
    };
    const fetcher = vi.fn(async () => Response.json(handshake));
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.handshake()).resolves.toEqual(handshake);
    expect(fetcher).toHaveBeenCalledWith("/api/desktop/handshake", undefined);
  });

  it("normalizes a startup handshake transport failure", async () => {
    const fetcher = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    });
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.handshake()).rejects.toMatchObject({
      name: "JinxClientError",
      message: "Failed to fetch",
      status: null,
    });
  });

  it("fails closed when the startup handshake contract version is incompatible", async () => {
    const fetcher = vi.fn(async () =>
      Response.json({
        contract_version: 2,
        api_version: "0.1.0",
        runtime_manifest_version: "self-hosted-v2",
        components: {},
        capabilities: {},
      }),
    );
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.handshake()).rejects.toMatchObject({
      name: "JinxClientError",
      message: "unsupported desktop handshake contract version: 2",
      status: null,
    });
  });

  it("fails closed when a capability has an unknown status", async () => {
    const fetcher = vi.fn(async () =>
      Response.json({
        contract_version: 1,
        api_version: "0.1.0",
        runtime_manifest_version: "self-hosted-v1",
        components: {
          api: { status: "healthy" },
          ollama: { status: "healthy" },
          comfyui: { status: "healthy" },
        },
        capabilities: {
          chat: { status: "ready" },
          image: { status: "supported" },
          video: { status: "supported" },
        },
      }),
    );
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.handshake()).rejects.toMatchObject({
      name: "JinxClientError",
      message: "invalid desktop handshake capability status for chat",
      status: null,
    });
  });

  it("lists archive generations through the owned Route Handler", async () => {
    const fetcher = vi.fn(async () =>
      Response.json({
        generations: [
          {
            id: "generation-1",
            kind: "image",
            model: "base",
            prompt: "a quiet observatory",
            created_at: "2026-08-28T10:00:00Z",
          },
        ],
      }),
    );
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.archive.list()).resolves.toEqual([
      {
        id: "generation-1",
        kind: "image",
        model: "base",
        prompt: "a quiet observatory",
        created_at: "2026-08-28T10:00:00Z",
      },
    ]);
    expect(fetcher).toHaveBeenCalledWith("/api/archive", undefined);
  });

  it("normalizes owned Route Handler failures at the client seam", async () => {
    const fetcher = vi.fn(async () => Response.json({ error: "local backend unavailable" }, { status: 503 }));
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.archive.list()).rejects.toMatchObject({
      name: "JinxClientError",
      message: "local backend unavailable",
      status: 503,
    });
  });

  it("normalizes transport failures at the client seam", async () => {
    const fetcher = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    });
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.archive.list()).rejects.toMatchObject({
      name: "JinxClientError",
      message: "Failed to fetch",
      status: null,
    });
  });

  it("keeps an archive-specific fallback when an error response has no JSON message", async () => {
    const fetcher = vi.fn(async () => new Response("bad gateway", { status: 502 }));
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.archive.readArtifact("generation-1")).rejects.toMatchObject({
      name: "JinxClientError",
      message: "couldn't load that image",
      status: 502,
    });
  });

  it("completes an archive operation without exposing polling to the caller", async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(Response.json({ job_id: "job-1" }))
      .mockResolvedValueOnce(Response.json({ status: "running" }))
      .mockResolvedValueOnce(Response.json({ status: "done" }));
    const sleep = vi.fn(async () => undefined);
    const client = createSelfHostedJinxClient({ fetcher, sleep });

    await expect(
      client.archive.runOperation({ name: "upscale_image", inputArtifactId: "generation-1" }),
    ).resolves.toBeUndefined();

    expect(fetcher).toHaveBeenNthCalledWith(1, "/api/operations/upscale_image", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ inputArtifactId: "generation-1" }),
    });
    expect(fetcher).toHaveBeenNthCalledWith(2, "/api/image/status/job-1", undefined);
    expect(fetcher).toHaveBeenNthCalledWith(3, "/api/image/status/job-1", undefined);
    expect(sleep).toHaveBeenCalledTimes(2);
  });

  it.each(["error", "cancelled", "interrupted"])(
    "stops polling and preserves the backend error for a %s job",
    async (status) => {
      const fetcher = vi
        .fn()
        .mockResolvedValueOnce(Response.json({ job_id: "job-1" }))
        .mockResolvedValueOnce(Response.json({ status, error: "renderer stopped" }));
      const sleep = vi.fn(async () => undefined);
      const client = createSelfHostedJinxClient({ fetcher, sleep });

      await expect(
        client.archive.runOperation({ name: "upscale_image", inputArtifactId: "generation-1" }),
      ).rejects.toMatchObject({
        name: "JinxClientError",
        message: "renderer stopped",
        status: null,
      });
      expect(fetcher).toHaveBeenCalledTimes(2);
      expect(sleep).toHaveBeenCalledTimes(1);
    },
  );

  it("reads an archive artifact through the authenticated client seam", async () => {
    const artifact = new Blob(["image-bytes"], { type: "image/png" });
    const fetcher = vi.fn(async () => new Response(artifact));
    const client = createSelfHostedJinxClient({ fetcher });

    const received = await client.archive.readArtifact("generation/1");

    expect(await received.text()).toBe("image-bytes");
    expect(received.type).toBe("image/png");
    expect(fetcher).toHaveBeenCalledWith("/api/archive/generation%2F1/file", undefined);
  });

  it("deletes one archive generation", async () => {
    const fetcher = vi.fn(async () => Response.json({ ok: true }));
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.archive.delete("generation/1")).resolves.toBeUndefined();
    expect(fetcher).toHaveBeenCalledWith("/api/archive/generation%2F1", { method: "DELETE" });
  });

  it("clears the archive", async () => {
    const fetcher = vi.fn(async () => Response.json({ ok: true }));
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.archive.clear()).resolves.toBeUndefined();
    expect(fetcher).toHaveBeenCalledWith("/api/archive", { method: "DELETE" });
  });

  it("reads diagnostics through the owned Route Handler", async () => {
    const diagnostics = {
      contract_version: 1,
      collected_at: "2026-08-29T00:00:00Z",
      handshake: {
        contract_version: 1,
        api_version: "0.1.0",
        runtime_manifest_version: "self-hosted-v1",
        components: {
          api: { status: "healthy" },
          ollama: { status: "healthy" },
          comfyui: { status: "unavailable", detail: "not reachable" },
        },
        capabilities: {
          chat: { status: "supported" },
          image: { status: "unavailable", reason: "ComfyUI is unavailable" },
          video: { status: "unavailable", reason: "ComfyUI is unavailable" },
        },
      },
      health: { gpu: [], services: [] },
      failures: [],
      actions: [
        {
          id: "retry-health",
          label: "Check again",
          status: "supported",
          description: "Run a fresh local handshake and component health check.",
        },
      ],
      system: { os: "Windows", os_release: "11", python: "3.12.0", gpu_count: 0 },
    };
    const fetcher = vi.fn(async () => Response.json(diagnostics));
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.diagnostics.get()).resolves.toEqual(diagnostics);
    expect(fetcher).toHaveBeenCalledWith("/api/desktop/diagnostics", undefined);
  });

  it("downloads a support bundle through the owned Route Handler", async () => {
    const bundle = new Blob(["reviewable diagnostics"], { type: "application/zip" });
    const fetcher = vi.fn(async () => new Response(bundle));
    const client = createSelfHostedJinxClient({ fetcher });

    const received = await client.diagnostics.createSupportBundle();

    expect(await received.text()).toBe("reviewable diagnostics");
    expect(received.type).toBe("application/zip");
    expect(fetcher).toHaveBeenCalledWith("/api/desktop/diagnostics/support-bundle", { method: "POST" });
  });

  it("exports a Jinx backup with the explicit media choice", async () => {
    const bundle = new Blob(["backup-bytes"], { type: "application/zip" });
    const fetcher = vi.fn(async () => new Response(bundle));
    const client = createSelfHostedJinxClient({ fetcher });

    const received = await client.backup.export(true);

    await expect(received.text()).resolves.toBe("backup-bytes");
    expect(fetcher).toHaveBeenCalledWith("/api/desktop/backup/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ include_media: true }),
    });
  });

  it("inspects and imports only an explicitly selected backup file", async () => {
    const review = {
      format: "jinx-backup",
      version: 1,
      created_at: "2026-08-29T00:00:00Z",
      schema_version: 15,
      includes_media: false,
      tables: { chat_sessions: 2 },
      model_references: [{ kind: "chat", key: "qwen3" }],
      media_files: 0,
      media_bytes: 0,
      missing_media: 0,
      checksums_verified: true,
    };
    const result = {
      inserted: { chat_sessions: 2 },
      media_imported: 0,
      media_skipped: 0,
      review,
      message: "Backup imported.",
    };
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(Response.json(review))
      .mockResolvedValueOnce(Response.json(result));
    const client = createSelfHostedJinxClient({ fetcher });
    const selected = new Blob(["selected backup"], { type: "application/zip" });

    await expect(client.backup.inspect(selected, "my-backup.zip")).resolves.toEqual(review);
    await expect(client.backup.import(selected, "my-backup.zip")).resolves.toEqual(result);

    expect(fetcher).toHaveBeenNthCalledWith(1, "/api/desktop/backup/inspect", {
      method: "POST",
      body: expect.any(FormData),
    });
    expect(fetcher).toHaveBeenNthCalledWith(2, "/api/desktop/backup/import", {
      method: "POST",
      body: expect.any(FormData),
    });
  });

  it("reads the verified model catalog and keeps its policy action typed", async () => {
    const catalog = {
      status: "verified",
      catalog_id: "jinx-model-catalog",
      catalog_version: "2026.08.0",
      verified_at: "2026-08-29T00:00:00Z",
      entries: [{ key: "base", status: "downloadable", action: "download" }],
      error: null,
    };
    const fetcher = vi.fn(async () => Response.json(catalog));
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.modelCatalog.get()).resolves.toEqual(catalog);
    expect(fetcher).toHaveBeenCalledWith("/api/desktop/model-catalog", undefined);
  });

  it("refreshes, accepts, starts, polls, and cancels a catalog download through owned routes", async () => {
    const catalog = {
      status: "verified",
      catalog_id: "jinx-model-catalog",
      catalog_version: "2026.08.0",
      verified_at: "2026-08-29T00:00:00Z",
      entries: [],
      error: null,
    };
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(Response.json(catalog))
      .mockResolvedValueOnce(Response.json({ key: "flux", accepted: true, accepted_at: "2026-08-29T00:00:00Z", fingerprint: "f" }))
      .mockResolvedValueOnce(Response.json({ job_id: "catalog-job" }))
      .mockResolvedValueOnce(Response.json({ status: "running", progress: 0.4, status_text: "fetching", error: null }))
      .mockResolvedValueOnce(Response.json({ ok: true }));
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.modelCatalog.refresh()).resolves.toEqual(catalog);
    await expect(client.modelCatalog.accept("flux")).resolves.toMatchObject({ key: "flux", accepted: true });
    await expect(client.modelCatalog.startDownload("flux")).resolves.toEqual({ job_id: "catalog-job" });
    await expect(client.modelCatalog.getDownloadStatus("catalog-job")).resolves.toMatchObject({
      status: "running",
      progress: 0.4,
    });
    await expect(client.modelCatalog.cancelDownload("catalog-job")).resolves.toEqual({ ok: true });

    expect(fetcher).toHaveBeenNthCalledWith(1, "/api/desktop/model-catalog/refresh", { method: "POST" });
    expect(fetcher).toHaveBeenNthCalledWith(2, "/api/desktop/model-catalog/entries/flux/accept", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ accepted: true }),
    });
    expect(fetcher).toHaveBeenNthCalledWith(3, "/api/desktop/model-catalog/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key: "flux" }),
    });
    expect(fetcher).toHaveBeenNthCalledWith(4, "/api/desktop/model-catalog/download/status/catalog-job", undefined);
    expect(fetcher).toHaveBeenNthCalledWith(5, "/api/desktop/model-catalog/download/catalog-job/cancel", { method: "POST" });
  });

  it("fails closed when a catalog entry action is unknown", async () => {
    const fetcher = vi.fn(async () =>
      Response.json({
        status: "verified",
        catalog_id: "jinx-model-catalog",
        catalog_version: "2026.08.0",
        verified_at: null,
        entries: [{ key: "base", status: "downloadable", action: "download-from-client-url" }],
        error: null,
      }),
    );
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.modelCatalog.get()).rejects.toMatchObject({
      name: "JinxClientError",
      message: "invalid model catalog entry status",
      status: null,
    });
  });

  it("exposes chat lifecycle and stream events through the typed port", async () => {
    const stream = new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode('data: {"status":"Thinking…"}\n\n'));
        controller.enqueue(new TextEncoder().encode('data: {"token":"hello"}\n\n'));
        controller.enqueue(new TextEncoder().encode('data: {"done":true,"reply":"hello","model":"qwen"}\n\n'));
        controller.close();
      },
    });
    const session = {
      id: "session-1",
      title: "A chat",
      updated_at: "2026-08-29T00:00:00Z",
      model: "qwen",
      workflow: "general",
      pinned: false,
    };
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(Response.json({ sessions: [session] }))
      .mockResolvedValueOnce(Response.json({ ...session, messages: [], temperature: 0.9, max_output_tokens: -1 }))
      .mockResolvedValueOnce(Response.json({ ...session, pinned: true }))
      .mockResolvedValueOnce(new Response(stream, { headers: { "Content-Type": "text/event-stream" } }))
      .mockResolvedValueOnce(Response.json({ ok: true }));
    const client = createSelfHostedJinxClient({ fetcher });
    const statuses: string[] = [];

    await expect(client.chat.listSessions("a" as string)).resolves.toEqual({ sessions: [session] });
    await expect(client.chat.getSession("session-1")).resolves.toMatchObject({ model: "qwen" });
    await expect(client.chat.updateSession("session-1", { pinned: true })).resolves.toMatchObject({ pinned: true });
    await expect(
      client.chat.streamMessage(
        { sessionId: "session-1", message: "hello" },
        { onStatus: (status) => statuses.push(status) },
      ),
    ).resolves.toMatchObject({ reply: "hello", model: "qwen" });
    await expect(client.chat.deleteSession("session-1")).resolves.toBeUndefined();

    expect(statuses).toEqual(["Thinking…"]);
    expect(fetcher).toHaveBeenNthCalledWith(1, "/api/chat/sessions?q=a", undefined);
    expect(fetcher).toHaveBeenNthCalledWith(2, "/api/chat/sessions/session-1", undefined);
    expect(fetcher).toHaveBeenNthCalledWith(3, "/api/chat/sessions/session-1", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pinned: true }),
    });
    expect(fetcher).toHaveBeenNthCalledWith(4, "/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: "hello", sessionId: "session-1" }),
    });
    expect(fetcher).toHaveBeenNthCalledWith(5, "/api/chat/sessions/session-1", { method: "DELETE" });
  });

  it("keeps image generation jobs and protected result reads behind the image port", async () => {
    const image = new Blob(["image-bytes"], { type: "image/png" });
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(Response.json({ job_id: "image-job", warning: null }))
      .mockResolvedValueOnce(
        Response.json({ status: "running", error: null, status_text: "rendering", progress: 0.5 }),
      )
      .mockResolvedValueOnce(new Response(image))
      .mockResolvedValueOnce(Response.json({ ok: true }))
      .mockResolvedValueOnce(Response.json({ models: [] }))
      .mockResolvedValueOnce(Response.json({ loras: [], max_stack_size: 4 }));
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(
      client.image.startGeneration({
        prompt: "a local scene",
        model: "sdxl",
        enhance: true,
        loras: [{ id: "style", strength: 0.8, region: "global" }],
      }),
    ).resolves.toEqual({ job_id: "image-job", warning: null });
    await expect(client.image.getStatus("image-job")).resolves.toMatchObject({ status: "running", progress: 0.5 });
    const received = await client.image.readResult("image-job");
    expect(received).toBeInstanceOf(Blob);
    await expect(received.text()).resolves.toBe("image-bytes");
    await expect(client.image.cancel("image-job")).resolves.toEqual({ ok: true });
    await expect(client.image.listModels()).resolves.toEqual({ models: [] });
    await expect(client.image.listLoras()).resolves.toEqual({ loras: [], max_stack_size: 4 });

    expect(fetcher).toHaveBeenNthCalledWith(1, "/api/image", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        prompt: "a local scene",
        model: "sdxl",
        enhance: true,
        loras: [{ id: "style", strength: 0.8, region: "global" }],
      }),
    });
    expect(fetcher).toHaveBeenNthCalledWith(3, "/api/image/result/image-job", undefined);
    expect(fetcher).toHaveBeenNthCalledWith(4, "/api/jobs/image-job/cancel", { method: "POST" });
  });

  it("keeps legacy model pulls behind the shared download port", async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(Response.json({ job_id: "model-job" }))
      .mockResolvedValueOnce(
        Response.json({ status: "running", progress: 0.25, status_text: "pulling", error: null }),
      );
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.modelDownloads.start("chat", "qwen3:8b")).resolves.toEqual({ job_id: "model-job" });
    await expect(client.modelDownloads.getStatus("model-job")).resolves.toMatchObject({
      status: "running",
      progress: 0.25,
    });

    expect(fetcher).toHaveBeenNthCalledWith(1, "/api/models/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind: "chat", key: "qwen3:8b" }),
    });
    expect(fetcher).toHaveBeenNthCalledWith(2, "/api/models/download/status/model-job", undefined);
  });

  it("reads and controls the self-hosted unified download queue", async () => {
    const queue = {
      jobs: [{
        id: "download-1",
        kind: "model_catalog_download",
        model: "catalog:base",
        display_name: "SDXL Base 1.0",
        source: "signed model catalog",
        license: "CreativeML Open RAIL++-M",
        status: "running",
        progress: 0.5,
        bytes_done: 50,
        bytes_total: 100,
        speed_bps: 10,
        eta_seconds: 5,
        status_text: null,
        error: null,
        resumable: true,
        can_pause: true,
        can_resume: false,
        can_cancel: true,
        can_retry: false,
        can_remove: false,
        created_at: "2026-08-29T00:00:00Z",
        updated_at: "2026-08-29T00:00:01Z",
      }],
      active_job_count: 1,
      active_transfer_count: 1,
    };
    const fetcher = vi.fn()
      .mockResolvedValueOnce(Response.json(queue))
      .mockResolvedValueOnce(Response.json({ ok: true, status: "paused" }))
      .mockResolvedValueOnce(Response.json({ ok: true, status: "queued" }))
      .mockResolvedValueOnce(Response.json({ ok: true }));
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.downloads.list()).resolves.toEqual(queue);
    await expect(client.downloads.pause("download-1")).resolves.toEqual({ ok: true, status: "paused" });
    await expect(client.downloads.resume("download-1")).resolves.toEqual({ ok: true, status: "queued" });
    await expect(client.downloads.cancel("download-1")).resolves.toEqual({ ok: true });

    expect(fetcher).toHaveBeenNthCalledWith(1, "/api/jobs/queue", undefined);
    expect(fetcher).toHaveBeenNthCalledWith(2, "/api/jobs/download-1/pause", { method: "POST" });
    expect(fetcher).toHaveBeenNthCalledWith(3, "/api/jobs/download-1/resume", { method: "POST" });
    expect(fetcher).toHaveBeenNthCalledWith(4, "/api/jobs/download-1/cancel", { method: "POST" });
  });
});
