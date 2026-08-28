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
});
