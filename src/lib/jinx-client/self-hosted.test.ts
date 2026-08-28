import { describe, expect, it, vi } from "vitest";

import { createSelfHostedJinxClient } from "./self-hosted";

describe("self-hosted Jinx client", () => {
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
});
