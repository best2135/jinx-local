import { describe, expect, it, vi } from "vitest";

import { createDesktopJinxClient } from "./desktop";
import { createSelfHostedJinxClient } from "./self-hosted";

const settingsWire = {
  name: "Jinx",
  tagline: "local and sharp",
  system_prompt: "be useful",
  hf_token: "hf-secret",
  chat_model: "qwen3:8b",
  image_model: "sdxl",
  video_model: "wan",
  internet_enabled: true,
  mcp_servers: [{ name: "Docs", url: "http://127.0.0.1:8001/mcp", enabled: true }],
  tool_router_model: "qwen3.5:9b",
  default_character_id: "character-1",
};

const settingsUpdate = {
  name: "Jinx",
  tagline: "new tagline",
  systemPrompt: "be concise",
  hfToken: "",
  chatModel: "qwen3:8b",
  imageModel: "sdxl",
  videoModel: "wan",
  internetEnabled: false,
  mcpServers: [{ name: "Docs", url: "http://127.0.0.1:8001/mcp", enabled: false }],
  toolRouterModel: "qwen3.5:9b",
};

describe("settings client boundary", () => {
  it("round-trips self-hosted settings through the owned Next route", async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(Response.json(settingsWire))
      .mockResolvedValueOnce(Response.json({ ...settingsWire, ...{ tagline: "new tagline", hf_token: "" } }));
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.settings.get()).resolves.toMatchObject({
      name: "Jinx",
      systemPrompt: "be useful",
      hfToken: "hf-secret",
      defaultCharacterId: "character-1",
      mcpServers: settingsWire.mcp_servers,
    });
    await expect(client.settings.update(settingsUpdate)).resolves.toMatchObject({ tagline: "new tagline", hfToken: "" });

    expect(fetcher).toHaveBeenNthCalledWith(1, "/api/settings", undefined);
    expect(fetcher).toHaveBeenNthCalledWith(2, "/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: "Jinx",
        tagline: "new tagline",
        system_prompt: "be concise",
        hf_token: "",
        chat_model: "qwen3:8b",
        image_model: "sdxl",
        video_model: "wan",
        internet_enabled: false,
        mcp_servers: settingsUpdate.mcpServers,
        tool_router_model: "qwen3.5:9b",
      }),
    });
  });

  it("filters desktop capabilities and never exposes a returned HF token", async () => {
    const fetcher = vi.fn(async () => Response.json(settingsWire));
    const client = createDesktopJinxClient({ baseUrl: "http://127.0.0.1:8123", accessToken: "launch-secret", fetcher });

    expect(client.settings.capabilities).toEqual({
      mobilePairing: false,
      credentialStore: "unavailable",
      mcpCredentialStore: "unavailable",
    });
    expect(client.connections.mobilePairing).toBe(false);
    await expect(client.settings.get()).resolves.toMatchObject({ name: "Jinx", hfToken: "" });
    await expect(client.settings.get()).resolves.not.toHaveProperty("hf-secret");
    await expect(client.connections.startPairing()).rejects.toMatchObject({
      name: "JinxClientError",
      status: 501,
      message: "mobile pairing is unavailable in the desktop edition",
    });
  });

  it("saves desktop preferences without sending an HF secret to FastAPI", async () => {
    const fetcher = vi.fn(async (...args: [RequestInfo | URL, RequestInit?]) => {
      void args;
      return Response.json({ ...settingsWire, hf_token: "" });
    });
    const credentialInvoker = vi.fn(async (): Promise<unknown> => ({ kind: "huggingFace", id: "default" }));
    const client = createDesktopJinxClient({
      baseUrl: "http://127.0.0.1:8123",
      accessToken: "launch-secret",
      fetcher,
      credentialInvoker,
    });

    await expect(client.settings.update(settingsUpdate)).resolves.toMatchObject({ hfToken: "" });
    const request = fetcher.mock.calls[0]?.[1];
    expect(JSON.parse(String(request?.body))).not.toHaveProperty("hf_token");
    expect(client.settings.capabilities.credentialStore).toBe("windows-credential-manager");
  });

  it("fails closed before a desktop settings update can persist credentials", async () => {
    const fetcher = vi.fn(async () => Response.json({ ok: true }));
    const client = createDesktopJinxClient({ baseUrl: "http://127.0.0.1:8123", accessToken: "launch-secret", fetcher });

    await expect(client.settings.update(settingsUpdate)).rejects.toMatchObject({
      name: "JinxClientError",
      status: 501,
      message: "desktop credential storage is unavailable until Windows Credential Manager integration is installed",
    });
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("maps representative characters, LoRAs, health, and pairing operations", async () => {
    const character = {
      id: "character-1",
      user_id: "local",
      name: "Nova",
      role: "guide",
      goal: "help",
      backstory: "",
      style_instructions: "",
      model_override: null,
      allow_web_search: false,
      allow_web_fetch: false,
      allowed_mcp_urls: [],
      lora_defaults: {},
      import_source: null,
      avatar_updated_at: null,
      archived_at: null,
      created_at: "2026-08-29T00:00:00Z",
      updated_at: "2026-08-29T00:00:00Z",
    };
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(Response.json({ characters: [character], default_character_id: "character-1" }))
      .mockResolvedValueOnce(Response.json({ loras: [], max_stack_size: 4 }))
      .mockResolvedValueOnce(Response.json({ gpu: [], containers: [{ name: "api", status: "healthy" }] }))
      .mockResolvedValueOnce(Response.json({ code: "ABC123", expires_at: "2026-08-29T00:05:00Z", host: "http://192.168.1.4:3000" }));
    const client = createSelfHostedJinxClient({ fetcher });

    await expect(client.characters.list(true)).resolves.toEqual({ characters: [character], default_character_id: "character-1" });
    await expect(client.loras.list()).resolves.toEqual({ loras: [], max_stack_size: 4 });
    await expect(client.system.get()).resolves.toEqual({ gpu: [], containers: [{ name: "api", status: "healthy" }] });
    await expect(client.connections.startPairing("lan")).resolves.toMatchObject({ code: "ABC123", host: "http://192.168.1.4:3000" });

    expect(fetcher).toHaveBeenNthCalledWith(1, "/api/characters?includeArchived=true", undefined);
    expect(fetcher).toHaveBeenNthCalledWith(2, "/api/loras", undefined);
    expect(fetcher).toHaveBeenNthCalledWith(3, "/api/system/health/web", undefined);
    expect(fetcher).toHaveBeenNthCalledWith(4, "/api/pairing/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ network: "lan" }),
    });
  });
});
