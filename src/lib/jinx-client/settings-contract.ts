import type { JinxSettings, JinxSettingsUpdate } from "./types";

/** FastAPI/Next settings wire shape. Keep this mapping outside workspaces. */
export interface SettingsWireResponse {
  name?: unknown;
  tagline?: unknown;
  system_prompt?: unknown;
  hf_token?: unknown;
  chat_model?: unknown;
  image_model?: unknown;
  video_model?: unknown;
  internet_enabled?: unknown;
  mcp_servers?: unknown;
  tool_router_model?: unknown;
  default_character_id?: unknown;
}

function stringValue(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function mcpServers(value: unknown) {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    if (!item || typeof item !== "object" || Array.isArray(item)) return [];
    const candidate = item as Record<string, unknown>;
    if (typeof candidate.name !== "string" || typeof candidate.url !== "string") return [];
    const credentialRef = typeof candidate.credential_ref === "string" && candidate.credential_ref.trim()
      ? candidate.credential_ref.trim()
      : null;
    return [{
      name: candidate.name,
      url: candidate.url,
      enabled: candidate.enabled === true,
      ...(credentialRef ? { credentialRef } : {}),
    }];
  });
}

/** Convert either adapter's response into the shared product contract. */
export function fromSettingsWire(payload: SettingsWireResponse, hfToken = stringValue(payload.hf_token)): JinxSettings {
  return {
    name: stringValue(payload.name, "Jinx"),
    tagline: stringValue(payload.tagline, "a local mind with a sharp edge."),
    systemPrompt: stringValue(payload.system_prompt),
    hfToken,
    chatModel: stringValue(payload.chat_model),
    imageModel: stringValue(payload.image_model),
    videoModel: stringValue(payload.video_model),
    internetEnabled: payload.internet_enabled === true,
    mcpServers: mcpServers(payload.mcp_servers),
    toolRouterModel: stringValue(payload.tool_router_model, "qwen3.5:9b"),
    defaultCharacterId: typeof payload.default_character_id === "string" ? payload.default_character_id : null,
  };
}

export function toSettingsWire(
  input: JinxSettingsUpdate,
  options: { includeHfToken?: boolean } = {},
): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    name: input.name,
    tagline: input.tagline,
    system_prompt: input.systemPrompt,
    ...(options.includeHfToken !== false ? { hf_token: input.hfToken } : {}),
    chat_model: input.chatModel,
    image_model: input.imageModel,
    video_model: input.videoModel,
    internet_enabled: input.internetEnabled,
    mcp_servers: input.mcpServers.map((server) => ({
      name: server.name,
      url: server.url,
      enabled: server.enabled,
      ...(server.credentialRef ? { credential_ref: server.credentialRef } : {}),
    })),
    tool_router_model: input.toolRouterModel,
  };
  return payload;
}
